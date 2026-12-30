"""Declared herd cohorts and per-animal, per-component treatment evidence.

The caller locks the task before changing a round. Existing completed tasks
are never backfilled: their historical scope cannot be reconstructed honestly.

Who a herd round targets (health-02): every ACTIVE animal except a purchase
batch's animals still in QUARANTINE. Those follow their batch's 45-day
protocol (quarantine-v2: the day-4 drench and ET + TT dose 1, the day-11
PPR, Goat Pox and FMD dose 1, the day-25 ET + TT and day-39 FMD boosters), and
its release refuses to run until those duties are done; claiming
them for a herd round as well scheduled a second live-vaccine or anthelmintic
course within days. An animal entered straight into QUARANTINE without a
batch owns no protocol, so it stays an ordinary round member. An operator
can still add any active animal explicitly, with a reason; a batch animal
still in quarantine only with the vet's order acknowledged (hfu-04,
api/health.py QUARANTINE_ROUND_ADDITION_DETAIL). Its batch's protocol duties
still list it, so its row names each pending one that gives a vaccine the
round asks it for (batch_duties_asking, hfu-17), and once the round records
the dose the duty's review and record leave it out (batch_duty_doses), but
for the ET + Tetanus duty, whose tetanus the herd's ET dose did not give.

The release (hfu-02, add_released_animals_to_open_rounds) gives the batch
back to the herd's rounds. Every open whole-herd round lists the released
animals its own rule admits, attributed to the releasing user and credited
with their protocol doses exactly like an explicit addition. A whole-herd
round that ran while the batch was on the farm (declared on or after its
arrival, or open on its arrival and closed before the release, hfu-13) and
closed DONE has given the herd a dose the batch never had: for what the
protocol does not give (CCPP, HS as seeded) the release issues one
herd-level catch-up round (QUARANTINE_CATCH_UP_ROUND_KEY) listing only that
batch's animals. Without it a batch that sat out a round the farm declares
for a vaccine its protocol does not give (an HS or CCPP round: since
herd-vaccines-01-cadence no cadence round asks one, the May round asking ET
only, and the cadence has had no CCPP round since cadence-jan27) waited a
year for the dose. An open whole-herd round
that also lists the batch (last year's, still PENDING for one straggler)
does not replace it (health-fu-01): nothing ties that round to the source's
cycle, and a skip of it would leave the batch unasked until the next one.
Both duties ask, and a dose recorded in either counts in the other
(credit_open_rounds). Young-stock course rounds are left alone (next
month's course round takes released stock), as are SKIPPED rounds (the
herd skipped the dose too) and rounds declared and closed before the batch
arrived (any later purchase waits for the next cycle).

Departures (hfu-07, leave_open_rounds). An animal that dies, is sold or is
culled leaves every open herd round that still asks it for a dose: the
status change records an exclusion ("Left the herd: dead on <date>"),
attributed to whoever recorded the departure, and closes a round with
nothing left to record. Before, the round counted the animal as owed for
good and stayed overdue. A dose recorded before the animal left stays on the
round, and closed rounds are history.

Young stock (health-03). The young-stock cohorts are defined in
services/young_stock.py; this module decides who each round asks, programme
by programme, so that no animal loses a dose to another round:

* Age gate. A whole-herd round leaves out an animal with a known or
  estimated birth date younger than the largest first-dose age among the
  round's programmes (health-07, register Q5 and Q8): a *course* programme's
  (FMD, PPR and Goat Pox at 4 months; ET at 2, so the May ET round is gated
  at 2), which the course doses at that age, and a programme outside the
  course by its own template age (HS at 4 months, so an HS round the farm
  declares is gated at 4; deworming at 2, so the June deworming round,
  worked as a check, lists goats from 2 months; a CCPP round the farm
  declares itself at its label's age). Before health-07 a
  programme outside the course added no gate, and those rounds listed
  newborns.
* Leaving an animal out. A round leaves out an animal only when *every*
  programme it would ask the animal for is already taken care of, and only
  while next month's young-stock round could still take the animal for it
  (young_stock.next_month_round_takes): the round it is left to may be
  skipped, or the animal excluded from it, after this snapshot, and next
  month's round, declared fresh, then asks. Taken care of means: for a
  young-stock round, owed by another open round of any kind and age (see
  owed_by_another_round_clause); for a whole-herd round, a first dose in
  next month's young-stock window (this month's round, declared after the
  whole-herd rounds, or an open one asks it first), or a booster this or
  last month's open booster round asks for (OWING_ROUND_HORIZON_MONTHS: an
  older open course round is an overdue duty and keeps nobody off the
  herd's pen list). An animal in the last month of its catch-up has no
  second chance, so it is listed by every round that would ask (verification
  round 3: a kid left out of the PPR round for a kids' round the manager
  then skipped went a year without PPR). An animal a round would ask for
  even one programme nobody else asks for joins the round, so a
  multi-programme round never drops the animal's other programmes. Overlaps
  between whole-herd rounds (last season's round still open) are as before.
* Overlaps that remain (an animal a round must take for one programme while
  another open round already asks it for a second) are reconciled by the
  evidence: every dose recorded for an animal is credited, by each open
  round's own rule, to every other open round that lists the animal
  (credit_open_rounds), so the second round stops asking for it and closes
  when nothing is left. Until that dose is recorded both rounds ask, so the
  progress read and the herd-round pen review name the other round on each
  such animal's row (other_rounds_asking, hfu-04): a dose given from one
  round's list is not given again from the other's.
"""

import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from types import MappingProxyType
from typing import Any, Literal

from sqlalchemy import (
    Date,
    Integer,
    String,
    Text,
    and_,
    cast,
    exists,
    false,
    func,
    insert,
    literal,
    or_,
    select,
    true,
    tuple_,
    union_all,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import array as postgresql_array
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    GOAT_PROFILE,
    MAX_BATCH_COUNT,
    MAX_TASK_TITLE_LENGTH,
    MEAT_SALE_AGE_MONTHS,
    MEAT_SALE_WEIGHT_KG,
    QUARANTINE_PROTOCOL,
    Animal,
    AnimalStatus,
    BreedingOutcome,
    BreedingRecord,
    Bucket,
    BucketMove,
    DeferralReason,
    ExclusionKind,
    Farm,
    HealthEvent,
    HealthEventType,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    KiddingRecord,
    MovementRestrictionAction,
    PrecreditRule,
    PurchaseBatch,
    Task,
    TaskCategory,
    TaskStatus,
    User,
    VaccineDeferral,
    VaccineFitnessMark,
    VaccineTemplate,
    WeightRecord,
    counted_dose_clause,
    live_health_event,
    quarantine_schedule,
    seller_unverified,
)
from ..models.helpers import (
    FMD_SPACING_EXEMPT_STEP_KEYS,
    LIVE_VACCINE_STEP_KEYS,
    QUARANTINE_DRENCH_DAY,
    QUARANTINE_LATE_DRENCH_LAST_DAY,
    QUARANTINE_RELEASE_DAY,
)
from ..models.medicine_reference import MACROCYCLIC_LACTONES
from ..utils import add_months, business_date, today, utcnow
from . import vaccine_deferrals
from ._common import _add_task
from .bakrid_guard import (
    BAKRID_CATCH_UP_DAYS,
    BAKRID_NO_FMD_DAYS,
    bakrid_catch_up_day,
    festival_hold_bakrid,
    no_fmd_from,
    qurbani_cohort,
    vaccine_hold_bakrid,
)
from .breeding import arrival_late_pregnant_looks, open_pregnancy_days
from .dashboard import fmd_sale_stock_clause
from .health import DATED_REPEAT_MIN_DAYS as DATED_REPEAT_MIN_DAYS
from .health import DEWORM_GAP_PROGRAMMES as DEWORM_GAP_PROGRAMMES
from .health import (
    ET_PROTOCOL_AUTHORITIES,
    ET_REPEAT_WINDOW_DAYS,
    ET_TEMPLATE,
    OWED_DOSE_SESSION_ROUND_KEY,
    PRE_KIDDING_ET_TEMPLATE,
    PRE_KIDDING_VACCINE_TITLE,
    QUARANTINE_CATCH_UP_ROUND_KEY,
    SEEDED_PROGRAMMES,
    TETANUS_TEMPLATE,
    VACCINE_FITNESS_VET_REVIEW_KEY,
    VOID_CATCH_UP_ROUND_KEY,
    YOUNG_STOCK_BOOSTER_ROUND_KEY,
    YOUNG_STOCK_FIRST_DOSE_ROUND_KEY,
    YOUNG_STOCK_ROUND_KEYS,
    YOUNG_STOCK_SECOND_DOSE_ROUND_KEY,
    DatedRepeat,
    DatedRepeatInputs,
    ProgrammeEvidence,
    ProgrammeSpec,
    _booster_interval,
    dose_template_names,
    et_dam_protection,
    herd_programme_round_programme,
    is_owed_session_round,
    is_protocol_authority,
    is_quarantine_catch_up_round,
    is_void_catch_up_round,
    is_young_stock_round,
    load_dated_repeat_inputs,
    load_dose_evidence,
    owes_on_schedule,
    programme_components_for_task,
    programmes_given_by_task,
    record_programme_names,
    record_programmes,
    schedule_standing,
    server_owned_components,
    target_is_blank,
    target_matches_template,
    template_names_for_task,
    title_gives_tetanus,
    vet_next_due,
)
from .herd_series import FIRST_ROUND_KEYS, next_whole_herd_round_date
from .vaccine_course import BOOSTER_COUNT_MIN_DAYS, next_vaccination_session, valid_dose_from
from .vaccine_course import LIVE_VACCINE_PROGRAMMES as LIVE_VACCINE_PROGRAMMES
from .vaccine_course import OWING_ROUND_HORIZON_MONTHS as OWING_ROUND_HORIZON_MONTHS
from .vaccine_course import owing_round_horizon as owing_round_horizon
from .vaccine_deferrals import DEFERRAL_RULES as DEFERRAL_RULES
from .vaccine_deferrals import (
    QUARANTINE_DRENCH_GAP_PROGRAMMES,
    QUARANTINE_DRENCH_SPACING_DAYS,
    BucketMoveFact,
    ClostridialAsk,
    Deferral,
    DeferralFacts,
    HoldAction,
    LatePregnantLook,
    ListedAsk,
    ListKind,
    LiveCourseDose,
    Mark,
    Service,
    fitness_defers,
    fmd_first_from,
    hold_since,
    hold_spans,
    stored_deferral_for,
)
from .vaccine_deferrals import deferral_for as deferral_for
from .young_stock import JUVENILE_DOSE_MAX_AGE_MONTHS as JUVENILE_DOSE_MAX_AGE_MONTHS
from .young_stock import (
    JUVENILE_SECOND_DOSE_BLOCKED_MONTHS,
    JUVENILE_SECOND_DOSE_MIN_GAP_DAYS,
    CourseProgramme,
    YoungStockRound,
    below_first_dose_age,
    course_credited_dose_ids,
    load_course,
    next_month_round_takes,
    precredit_course_coverage,
    step_asking,
    step_member_clause,
    with_dated_repeats,
    with_early_courses,
    young_stock_round_of,
)

# hfu-08 (register Q1, decided 18 December 2026): how a whole-herd round
# credits an earlier dose, per programme (VaccineTemplate.precredit_rule,
# health-07's column; services/herd_series):
#
# * 'reach' (FMD, ET, PPR, Goat Pox; HS, CCPP and Anthrax): a round
#   snapshotted on day S credits the animal's latest live dose on or before S
#   only while the dose's repeat date (the dose plus repeat_months) reaches
#   the programme's next whole-herd round after S
#   (herd_series.next_whole_herd_round_date) less
#   PRECREDIT_REACH_TOLERANCE_DAYS. A lone first dose of a booster programme
#   counts only while its booster date (a vet-set next-due date, else the
#   dose plus the booster interval) is also after S. A dated repeat (a
#   completed course's dose, or a dose of a programme with no booster, that
#   carries a vet-set or farm-protocol next-due date) is asked by no duty on
#   its date yet (the booster-and-repeat round is
#   dated-repeats-and-young-stock-guards'), so the round that asks it is the
#   programme's next whole-herd round: it counts once its date is more than
#   PRECREDIT_REACH_TOLERANCE_DAYS after S and reaches that round less the
#   tolerance (dated_repeat_floor), or, for a dose from the tolerance before
#   S whose own repeat date reaches, while its date is more than the
#   tolerance after S (dated_repeat_credited; hfu-08 verification round 1).
#   A PPR or Goat Pox dose given under JUVENILE_DOSE_MAX_AGE_MONTHS counts
#   only while the animal is under JUVENILE_CREDIT_MAX_AGE_MONTHS, and until
#   then by that juvenile rule alone: a vet-set date on it (the 7-month
#   second dose) counts while it is after S, never by dated_repeat_floor, so
#   no round gives the second live dose before 7 months unless the vet's own
#   date has passed (verification round 2). So adults go at most one repeat
#   interval plus the tolerance between doses: FMD 6 months + 28 days, ET 12
#   months + 28 days, PPR and Goat Pox 36 months + 28 days.
#
#   The round's own dose (verification round 2): a latest dose dated on S
#   itself counts whatever its due date. It is the dose the round gives:
#   credit_open_rounds judges a dose given while a round is open as of the
#   dose's own day, the void's re-credit does the same, and a void catch-up's
#   herd rule counts any dose from the day the closed round took the animal
#   in (herd_anchor_credit). A round that went on asking would only give a
#   second dose within days, which counts for nothing (doses less than
#   BOOSTER_COUNT_MIN_DAYS apart are one dose), while the vet's short
#   booster or repeat date stays as it was. Such a date then has no duty
#   (the known gap: dated-repeats-and-young-stock-guards' booster-and-repeat
#   round asks it); the schedule page shows it.
# * 'none' (Deworming): no earlier dose is credited, only the round's own: a
#   latest dose dated on the day the rule judges (health-08-worm-checks). A
#   worm check lists every goat its pens hold from 2 months, however recently
#   drenched (register Q1: "worm checks get no credit"), and a drench given
#   while it is open counts for it wherever it is recorded: through another
#   open worm check that lists the goat, a kid-pen count, or the goat's own
#   record (credit_open_rounds judges such a dose as of its own day). Before,
#   a goat two open checks listed stayed owed in the second after its drench
#   in the first, so the crew drenched it again or excluded it by hand.
#   Every programme's rule before hfu-08, a dose within half the repeat
#   interval ('fraction', PRECREDIT_REPEAT_FRACTION), is deleted: no seeded
#   programme had it since hfu-08, and migration c8e0a2b4d6f9 narrows the
#   template CHECK (register Q1: "the fraction is deleted").
# * No rule: no credit.
#
# Doses of a programme less than BOOSTER_COUNT_MIN_DAYS apart are one dose,
# the earliest (services/vaccine_course): the round reads the latest dose's
# group (its doses less than 14 days before it) as one dose dated on the
# group's first, and a dose at least 14 days after an earlier one completes
# the course. A pre-kidding ET + TT dose counts as an ET and a Tetanus dose
# (health.dose_template_names).
#
# The herd credit reads records by linkage (_dose_of_template: the
# programme's dose templates): its latest-dose and vet-date probes miss a
# later record of the programme typed under another template or none (an
# 'ET + TT' vial under Tetanus), so the credit can rest on an older linked
# dose and its date. The schedule page reads such a record by its text
# (health.record_programme_names); the void path reads it as a same-day twin
# (counted_as_dose). Storing each record's programmes at write time would
# close the gap; it has no owner yet.
#
# Why 28 days: the goat schedules boost killed vaccines 3-4 weeks after the
# first dose (ICAR-CIRG, ICAR-IVRI), so a dose from the 4 weeks before a
# round is never followed by another sooner than a normal booster, and NADCP
# lets one mass round run 30 days.
PRECREDIT_REACH_TOLERANCE_DAYS = 28
_logger = logging.getLogger("goatfarm.health_rounds")

# Maternal PPR antibody can be detectable up to 6 months (Balamurugan 2012,
# ICAR-IVRI): a PPR or Goat Pox dose given younger than
# JUVENILE_DOSE_MAX_AGE_MONTHS (services/young_stock since
# dated-repeats-and-young-stock-guards: the kids' second-dose step reads the
# same age) is credited only while the animal is younger than
# JUVENILE_CREDIT_MAX_AGE_MONTHS, so the animal's first whole-herd round from
# that age gives it a second dose.
JUVENILE_CREDIT_MAX_AGE_MONTHS = 7
# Outbreak and programme-start rounds (herd-vaccines-02-conditional) do not
# use the reach rule: they list every eligible animal whose latest dose is
# older than these days (a newly enabled conditional programme: its repeat
# interval). No such round exists yet.
OUTBREAK_CREDIT_DAYS: Mapping[str, int] = MappingProxyType(
    {"PPR": 365, "Goat Pox": 365, "FMD": 28, ET_TEMPLATE: 28}
)


# health-08-worm-checks (register Q8, CAL-DEWORMING, LITTER-CHECKS, decided 18
# December 2026): no calendar drench. The worm checks are herd-level
# DEWORMING rounds of the Deworming programme (gated at its 2-month
# first-dose age, credit rule 'none'), each worked as a check: FAMACHA and the
# Five Point Check for every listed goat, one pooled dung sample per pen, and
# a drench only for the goats and pens the rules pick
# (services/cadence._CALENDAR_ROUNDS for the months).
#
# * WORM_CHECK_ROUND_KEY: 1 June, 1 August and 1 October, every pen (the old
#   deworming round's key, kept for its history and dedupe).
# * PREKIDDING_WORM_CHECK_KEY: 1 February, the late-pregnant, kidding and
#   nursing pens and the kid pens only (the A window's pre-kidding check; the
#   June and October checks are the B and C windows').
# * KID_PEN_WORM_COUNT_KEY: the kid pens on the 15th before a month whose
#   kids' round gives a kid in them its 4-month vaccines, when the kid pens
#   were last counted more than 75 days before (services/cadence).
WORM_CHECK_ROUND_KEY = "deworming_round"
PREKIDDING_WORM_CHECK_KEY = "prekidding_worm_check"
KID_PEN_WORM_COUNT_KEY = "kid_pen_worm_count"
WORM_CHECK_ROUND_KEYS: frozenset[str] = frozenset(
    {WORM_CHECK_ROUND_KEY, PREKIDDING_WORM_CHECK_KEY, KID_PEN_WORM_COUNT_KEY}
)
# The pens a worm check lists, when not every pen (round_cohort_for_task).
WORM_CHECK_PENS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        PREKIDDING_WORM_CHECK_KEY: (
            Bucket.PREGNANCY_LATE.value,
            Bucket.DELIVERY.value,
            Bucket.RECOVERY.value,
            Bucket.MALE_KIDS.value,
            Bucket.FEMALE_KIDS.value,
        ),
        KID_PEN_WORM_COUNT_KEY: (Bucket.MALE_KIDS.value, Bucket.FEMALE_KIDS.value),
    }
)
# A pen whose pooled count is at or over its limit (eggs per gram, no larval
# culture) is drenched (register CAL-DEWORMING; WormBoss's goat guide for the
# summer-rainfall zone: does pre-kidding 200, goats under 18 months or bucks
# 400, does dry to mid-pregnancy 500). RECOVERY takes 200 (counts stay high
# into early lactation), BREEDING 400 (the bucks live there) and FOUNDATION
# 400 (doelings under 18 months). The worm-check guide on the herd-round
# panel states them; the stored counts and the pen decision are tst-scores'.
WORM_CHECK_PEN_EPG_LIMITS: Mapping[str, int] = MappingProxyType(
    {
        Bucket.PREGNANCY_LATE.value: 200,
        Bucket.DELIVERY.value: 200,
        Bucket.RECOVERY.value: 200,
        Bucket.MALE_KIDS.value: 400,
        Bucket.FEMALE_KIDS.value: 400,
        Bucket.FOUNDATION.value: 400,
        Bucket.BREEDING.value: 400,
        Bucket.PREGNANCY_EARLY.value: 500,
        Bucket.RESTING.value: 500,
    }
)
# In these pens a pen over its limit is drenched except its refugia goats:
# 18 months or older, not a buck, FAMACHA 1-2 and body score 3 or more.
WORM_CHECK_REFUGIA_PENS: tuple[str, ...] = (
    Bucket.FOUNDATION.value,
    Bucket.BREEDING.value,
    Bucket.PREGNANCY_EARLY.value,
    Bucket.RESTING.value,
)
# The day of a check month by which the checked pens are drenched: kid pens by
# the 3rd, every pen by the 5th (register H08-GAP and CAL-DEWORMING), so a
# drench lands at least DEWORM_TO_VACCINE_PLAN_DAYS before the next
# whole-herd PPR, Goat Pox, FMD, HS or CCPP round. The titles state them.
WORM_CHECK_DRENCH_BY_DAY = 5
KID_PEN_DRENCH_BY_DAY = 3

# H08-GAP (register, decided 18 December 2026): a drench and a PPR, Goat Pox,
# FMD, HS or CCPP dose of the same goat less than DEWORM_VACCINE_WARN_DAYS
# apart, in either order, is a soft warning on the review and on a one-animal
# record (drench_vaccine_gaps), never a block: a government campaign or
# outbreak dose is always given, and a goat at FAMACHA 4-5 or with bottle jaw
# is drenched at once. ICAR-IVRI's 7-14 days and ICAR-CIRG's "at least 15"
# agree that under 7 is too short; ivermectin given the same day as FMD
# vaccine cut sheep's FMD protection from 37.5% to 6.25%. The clostridial
# toxoids (ET, TT, the pre-kidding ET + TT) are exempt. The farm's own
# schedules plan DEWORM_TO_VACCINE_PLAN_DAYS (CIRG's 15) where that costs no
# protection: the worm checks' drench-by days (never in quarantine, whose
# protocol keeps its own spacing).
DEWORM_VACCINE_WARN_DAYS = 7
DEWORM_TO_VACCINE_PLAN_DAYS = 15
# DEWORM_GAP_PROGRAMMES (PPR, Goat Pox, FMD, HS, CCPP) lives in
# services/health since dated-repeats-and-young-stock-guards (the kids' rounds'
# give-from day reads it too) and is re-exported here.


def reach_threshold(programme: str, day: date, repeat_months: float | None) -> date | None:
    """The day a dose's due date must reach for a round snapshotted on
    ``day`` to credit it (hfu-08): the programme's next whole-herd round
    after ``day`` less PRECREDIT_REACH_TOLERANCE_DAYS. None when the
    programme has neither a series nor a repeat interval: no round credits
    it."""
    next_round = next_whole_herd_round_date(programme, day, repeat_months)
    if next_round is None:
        return None
    return next_round - timedelta(days=PRECREDIT_REACH_TOLERANCE_DAYS)


def earliest_reaching_dose_day(threshold: date, repeat_months: float) -> date:
    """The earliest dose date whose repeat date (the dose plus
    ``repeat_months`` whole months, as add_months and the schedule page count
    them) is on or after ``threshold``: the set-based credit compares dose
    dates with it, so the SQL and the pure rule clamp month ends alike."""
    months = int(repeat_months)
    day = add_months(threshold, -months)
    while add_months(day, months) < threshold:
        day += timedelta(days=1)
    return day


def dated_repeat_floor(day: date, threshold: date) -> date:
    """The first vet or protocol next-due date on a dated repeat that a round
    snapshotted on ``day`` credits (hfu-08 verification round 1): the reach
    threshold (the programme's next whole-herd round less the tolerance),
    and never a date within PRECREDIT_REACH_TOLERANCE_DAYS of ``day``."""
    return max(threshold, day + timedelta(days=PRECREDIT_REACH_TOLERANCE_DAYS + 1))


def dated_repeat_credited(
    *,
    vet: date,
    first: date,
    reaches: bool,
    day: date,
    threshold: date,
    asked_on_date: bool = False,
) -> bool:
    """A dated repeat (a vet-set or farm-protocol next-due date ``vet`` on
    the latest dose group of a completed course, or of a programme with no
    booster, first dosed on ``first``) counts for a round snapshotted on
    ``day`` (register Q1, hfu-08 verification round 1).

    Its due date is the vet's or protocol date, and the register credits a
    dated repeat "while its date is more than 28 days after S" only once a
    duty asks for it on that date; until that duty exists "the reach test
    applies to the date". No duty asks yet (the booster-and-repeat round is
    dated-repeats-and-young-stock-guards'; the young-stock booster rounds
    take only unboosted courses), so the round that asks such an animal is
    the programme's next whole-herd round, and the date must reach it less
    the tolerance: credited once ``vet`` is on or after
    dated_repeat_floor(day, threshold).

    One exception keeps the register's reason for the tolerance: a dose
    from the PRECREDIT_REACH_TOLERANCE_DAYS before ``day`` whose own repeat
    reaches the threshold (``reaches``) counts while its date is more than
    the tolerance after ``day``.

    Two doses never reach this rule (herd_window_credit and its set-based
    twin decide them first; hfu-08 verification round 2):

    * a dose dated on ``day`` itself is the round's own dose and counts
      whatever date the vet wrote on it, so a dose given while a round is
      open covers that round (credit_open_rounds judges it as of its own
      day), as before hfu-08;
    * a PPR or Goat Pox dose given under JUVENILE_DOSE_MAX_AGE_MONTHS is
      judged by the juvenile rule: its date counts while it is after
      ``day``, and only while the animal is under
      JUVENILE_CREDIT_MAX_AGE_MONTHS.

    The seam (dated-repeats-and-young-stock-guards, register Q1 and
    KNOWN-GAP): the booster and repeat round of the date's month asks a
    completed FMD or ET course's dated repeat on its date, so with
    ``asked_on_date`` the dose counts while its date is more than the
    tolerance after ``day`` (herd_window_credit and its set-based twin
    decide ``asked_on_date``: a vet's date on FMD or ET, or for ET a stamped
    protocol date as the one rule derives it, never a Qurbani lot male's FMD
    date inside his Bakrid's FMD hold, which no round may give: the last
    herd FMD round before the hold gives it). PPR and Goat Pox keep the reach
    on the date.
    """
    tolerance = timedelta(days=PRECREDIT_REACH_TOLERANCE_DAYS)
    if asked_on_date:
        return vet > day + tolerance
    if vet >= dated_repeat_floor(day, threshold):
        return True
    return reaches and first >= day - tolerance and vet > day + tolerance


# The programmes whose completed course's dated repeat the booster and repeat
# round asks on its date (dated-repeats-and-young-stock-guards).
_ASKED_ON_DATE_PROGRAMMES: frozenset[str] = frozenset({"FMD", ET_TEMPLATE})


def fmd_hold_festivals(start: date, end: date) -> list[date]:
    """The Bakrid festivals whose FMD hold (bakrid_guard.vaccine_hold_bakrid
    with fmd: from Bakrid - 60 to the day before the catch-up) is open on
    some day from ``start`` to ``end``: a Qurbani lot male's FMD date inside
    one keeps hfu-08's reach floor in the herd credit."""
    found: list[date] = []
    day = start
    while day <= end:
        festival = vaccine_hold_bakrid(day, fmd=True)
        if festival is None:
            day += timedelta(days=1)
            continue
        if festival not in found:
            found.append(festival)
        day = festival + timedelta(days=BAKRID_CATCH_UP_DAYS)
    return found


def fmd_hold_span(festival: date) -> tuple[date, date]:
    """The days the Bakrid FMD hold of ``festival`` keeps FMD from its lot."""
    return (
        festival - timedelta(days=BAKRID_NO_FMD_DAYS),
        festival + timedelta(days=BAKRID_CATCH_UP_DAYS - 1),
    )


def herd_window_credit(
    template: ProgrammeSpec,
    evidence: ProgrammeEvidence | None,
    day: date,
    *,
    dob: date | None = None,
    dated_repeat: DatedRepeat | None = None,
    fmd_hold_spans: Sequence[tuple[date, date]] = (),
) -> int | None:
    """The dose a herd round snapshotted on ``day`` pre-credits, or None (hfu-09).

    The pure twin of precredit_recent_coverage (_recent_dose_conditions), by
    the template's precredit_rule (hfu-08; see PRECREDIT_REACH_TOLERANCE_DAYS).
    'reach' credits the animal's latest dose on or before ``day``, read with
    its doses less than 14 days before it as one dose dated on their first:

    * a latest dose dated on ``day`` itself, the round's own dose, whatever
      its due date (verification round 2: the day credit_open_rounds judges
      a dose given while a round is open by is that dose's own day);
    * a lone first dose of a booster programme (no dose 14 or more days
      before the latest) while its booster date (a vet-set date on the
      group, else the first dose plus the interval) is after ``day`` and its
      repeat date reaches the next whole-herd round less the tolerance;
    * a dated repeat (a vet-set or protocol next-due date on the group of a
      completed course, or of a programme with no booster) by
      dated_repeat_credited: once that date reaches the next whole-herd
      round less the tolerance and is more than the tolerance after
      ``day`` (dated_repeat_floor), or, for a group from the tolerance
      before ``day`` whose repeat date reaches, while that date is more than
      the tolerance after ``day``;
    * any other dose while its repeat date reaches the next whole-herd round
      less the tolerance;

    and a PPR or Goat Pox dose given under 6 months (``dob``: the animal's
    known or estimated birth date; None counts the dose as an adult's) only
    while the animal is under 7 months, its vet-set date (the 7-month second
    dose, say) while that date is after ``day``, never by the dated-repeat
    floor (verification round 2).

    'none' (Deworming, health-08-worm-checks) credits only the round's own
    dose: the latest dose on or before ``day`` when it is dated on ``day``.
    No rule credits nothing.

    dated-repeats-and-young-stock-guards (the seam): a vet's date on a
    completed FMD or ET course counts while it is more than the tolerance
    after ``day`` (dated_repeat_credited's ``asked_on_date``), unless the
    animal is a Qurbani lot male and an FMD date falls in one of his
    ``fmd_hold_spans`` (fmd_hold_span). A date stored with an ET protocol
    authority is never a vet's date or a booster date (health.vet_next_due):
    on a completed ET course carrying such a stamp in its latest group the
    protocol date as the one rule derives it (``dated_repeat``,
    health.dated_repeat_of as of ``day``, of the same group) counts while it
    is more than the tolerance after ``day``; any other undated or
    unstamped completed course keeps the plain reach.
    """
    if evidence is None or template.precredit_rule not in (
        PrecreditRule.REACH.value,
        PrecreditRule.NONE.value,
    ):
        return None
    by_id = {dose.event_id: dose for dose in evidence.doses}
    if evidence.primary is not None:
        by_id.setdefault(evidence.primary.event_id, evidence.primary)
    ordered = sorted(
        (dose for dose in by_id.values() if dose.event_date <= day),
        key=lambda dose: (dose.event_date, dose.event_id),
    )
    if template.precredit_rule == PrecreditRule.NONE.value:
        # The round's own dose only: a worm check credits no earlier drench.
        return ordered[-1].event_id if ordered and ordered[-1].event_date == day else None
    threshold = reach_threshold(template.name, day, template.repeat_months)
    if not ordered or threshold is None:
        return None
    latest = ordered[-1]
    group_from = latest.event_date - timedelta(days=BOOSTER_COUNT_MIN_DAYS - 1)
    group = [dose for dose in ordered if dose.event_date >= group_from]
    first = group[0]
    vet = vet_next_due(group)
    stamped = any(
        dose.next_due_date is not None and is_protocol_authority(dose.next_due_authority)
        for dose in group
    )
    reaches = bool(template.repeat_months) and first.event_date >= earliest_reaching_dose_day(
        threshold, float(template.repeat_months or 0)
    )
    boosted = any(
        dose.event_date <= latest.event_date - timedelta(days=BOOSTER_COUNT_MIN_DAYS)
        for dose in ordered
    )
    # A PPR or Goat Pox dose given under 6 months: counted only until the
    # animal is 7 months old.
    juvenile_until = (
        add_months(dob, JUVENILE_CREDIT_MAX_AGE_MONTHS)
        if template.juvenile_revaccination
        and dob is not None
        and first.event_date < add_months(dob, JUVENILE_DOSE_MAX_AGE_MONTHS)
        else None
    )
    if latest.event_date == day:
        # The round's own dose (see PRECREDIT_REACH_TOLERANCE_DAYS).
        credited = True
    elif template.booster_weeks and not boosted:
        booster_on = (
            vet
            if vet is not None
            else first.event_date + _booster_interval(float(template.booster_weeks))
        )
        credited = booster_on > day and reaches
    elif vet is not None and juvenile_until is not None:
        # The juvenile rule decides a juvenile dose: its vet date while it
        # is after the round, never the dated-repeat floor.
        credited = vet > day and reaches
    elif vet is not None:
        held = template.name == "FMD" and any(start <= vet <= end for start, end in fmd_hold_spans)
        credited = dated_repeat_credited(
            vet=vet,
            first=first.event_date,
            reaches=reaches,
            day=day,
            threshold=threshold,
            asked_on_date=template.name in _ASKED_ON_DATE_PROGRAMMES and not held,
        )
    elif (
        stamped
        and template.name == ET_TEMPLATE
        and dated_repeat is not None
        and dated_repeat.kind == "protocol"
        and dated_repeat.stamped
        and dated_repeat.group_first == first.event_date
    ):
        credited = dated_repeat.due > day + timedelta(days=PRECREDIT_REACH_TOLERANCE_DAYS)
    else:
        credited = reaches
    if not credited:
        return None
    if juvenile_until is not None and day >= juvenile_until:
        return None
    return latest.event_id


def herd_anchor_credit(
    template: ProgrammeSpec,
    evidence: ProgrammeEvidence | None,
    anchor: date,
    *,
    dob: date | None = None,
    dated_repeat: DatedRepeat | None = None,
    fmd_hold_spans: Sequence[tuple[date, date]] = (),
) -> int | None:
    """The dose a herd round that took the animal in on ``anchor`` counts (hfu-09).

    The pure twin of an open round's re-credit of one target
    (services/health_void._recredit_open_rounds): the dose its snapshot rule
    credits on that day (herd_window_credit, which reads the animal's birth
    date ``dob`` for a juvenile dose, and counts a dose dated on that day as
    the round's own), or else the newest dose given after that day, the dose
    the round asked for (credit_open_rounds counts it as of the later of its
    date and the round's due date, its own day, whatever date the vet set on
    it). So any dose from ``anchor`` on counts.
    """
    credited = herd_window_credit(
        template,
        evidence,
        anchor,
        dob=dob,
        dated_repeat=dated_repeat,
        fmd_hold_spans=fmd_hold_spans,
    )
    if credited is not None:
        return credited
    later = [dose for dose in (evidence.doses if evidence else ()) if dose.event_date > anchor]
    return later[0].event_id if later else None


# A whole-herd round leaves an animal out for an open young-stock round's
# sake only while that round is the current or the previous month's: due on
# or after the 1st of the month before the snapshot (owing_round_horizon).
# An older open course round is an overdue duty, not the course giving the
# dose: a May FMD booster round nobody worked must not keep a kid off the
# pen list of September's FMD round, or of any later one while it stays open
# (health-03 verification round 2). Before health-03 every eligible animal
# was on that list. The double listing that results is reconciled by the
# evidence: a dose recorded in either round is credited to the other
# (credit_open_rounds), which closes when nothing is left. A young-stock
# round still defers to an open round of any age that asks the dose, while
# next month's round could take the animal back: the animal already has
# that duty on the board, and re-issuing the same course step every other
# month would only list the same dose again.
# The constant and owing_round_horizon live in services/vaccine_course, so
# the one deferral rule (services/vaccine_deferrals) reads the same horizon
# for the open rounds that ask a clostridial dose (FMD_CLOSTRIDIAL_SPACING).

# Why a herd round cannot be declared: nobody its rule admits is on the farm
# today. Byte-pinned by the client (server-error-phrases.ts), which shows the
# round panel's own nothing-to-start sentence in the worker's language.
ROUND_HAS_NO_MEMBERS_DETAIL = (
    "No active animal outside batch quarantine can join this round; "
    "batch quarantine animals follow their quarantine protocol, and kids "
    "below a course programme's first-dose age follow the young-stock course"
)


def is_herd_round(task: Task) -> bool:
    return (
        task.category in ("VACCINE", "DEWORMING")
        and task.animal_id is None
        and task.purchase_batch_id is None
    )


# Programmes a purchase batch's 45-day protocol gives (models/helpers
# QUARANTINE_STEPS), read as each duty's dose is recorded and given
# (programmes_given_by_task, hfu-09): Deworming, PPR, ET and Tetanus (the
# ET + TT steps' vial gives both), Goat Pox and FMD as seeded. A released
# animal owes a whole-herd round that closed during its quarantine only the
# round's other components (CCPP, HS). A booster programme counts as given:
# the protocol's lone dose primes it and the young-stock booster rounds ask
# for the booster on its date.
QUARANTINE_PROTOCOL_PROGRAMMES: frozenset[str] = frozenset(
    name
    for _offset, category, title in QUARANTINE_PROTOCOL
    if category in (TaskCategory.VACCINE, TaskCategory.DEWORMING)
    for name in programmes_given_by_task(title, category.value)
)


def quarantine_protocol_programmes(batch: PurchaseBatch) -> frozenset[str]:
    """quarantine-v2 (R23, Q7): the programmes ``batch``'s own protocol gives
    (its scheduled VACCINE and DEWORMING steps): HS only for a batch whose
    protocol gave it (``hs_in_protocol``), so a release owes a closed HS round
    to a batch bought without HS and never to one that had it."""
    return frozenset(
        name
        for item in quarantine_schedule(batch)
        if item["category"] in (TaskCategory.VACCINE.value, TaskCategory.DEWORMING.value)
        for name in programmes_given_by_task(item["title"], item["category"])
    )


# Herd rounds a batch's release never joins or catches up: the young-stock
# course (next month's round takes released stock by the course's own rule)
# and the catch-up rounds themselves (each lists its own animals only: one
# batch's, or those a voided health record left owing a dose, hfu-09).
_RELEASE_IGNORES_ROUND_KEYS: frozenset[str] = YOUNG_STOCK_ROUND_KEYS | {
    QUARANTINE_CATCH_UP_ROUND_KEY,
    VOID_CATCH_UP_ROUND_KEY,
    # herd-round-deferrals-and-spacing: an owed-dose round lists only the
    # animals its session listed; released stock reaches one at the next
    # session (I9).
    OWED_DOSE_SESSION_ROUND_KEY,
}

RELEASED_FROM_QUARANTINE_REASON = "Released from quarantine (batch #{batch_id})"
# Why a departed animal left a round (hfu-07, leave_open_rounds): its status
# in lower case (dead, sold or culled) and the farm-local departure date.
LEFT_THE_HERD_REASON = "Left the herd: {status} on {date}"
_CATCH_UP_TITLE = (
    "Catch-up after quarantine (batch #{batch_id}): {components} — the herd had this "
    "vaccine while the batch was in quarantine; listed animals only"
)


def joins_released_batches(task: Task) -> bool:
    """A whole-herd round, which a purchase batch's release joins while it is
    open and catches up once it is closed (hfu-02)."""
    return is_herd_round(task) and task.title_key not in _RELEASE_IGNORES_ROUND_KEYS


def _whole_herd_round_clause() -> ColumnElement[bool]:
    """SQL twin of joins_released_batches over ``Task``."""
    return and_(
        Task.category.in_(("VACCINE", "DEWORMING")),
        Task.animal_id.is_(None),
        Task.purchase_batch_id.is_(None),
        or_(
            Task.title_key.is_(None),
            Task.title_key.not_in(sorted(_RELEASE_IGNORES_ROUND_KEYS)),
        ),
    )


def in_batch_quarantine_clause() -> ColumnElement[bool]:
    """A purchase-batch animal still in quarantine, governed by its protocol."""
    return and_(
        Animal.current_bucket == Bucket.QUARANTINE.value,
        Animal.purchase_batch_id.is_not(None),
    )


def round_eligibility_clause(farm_id: int) -> ColumnElement[bool]:
    """The single rule every herd-round snapshot declares its cohort by.

    ACTIVE animals of the farm, except a purchase batch's animals still in
    QUARANTINE (see the module docstring). Cadence, POST /rounds/{id}/start
    and the progress read's available additions all use exactly this rule.
    """
    return and_(
        Animal.farm_id == farm_id,
        Animal.status == AnimalStatus.ACTIVE.value,
        or_(
            Animal.current_bucket != Bucket.QUARANTINE.value,
            Animal.purchase_batch_id.is_(None),
        ),
    )


async def farm_has_round_eligible_animals(db: AsyncSession, farm_id: int) -> bool:
    """Bounded existence probe: could a herd round snapshot anyone today?"""
    probe = (
        await db.execute(select(Animal.id).where(round_eligibility_clause(farm_id)).limit(1))
    ).scalar_one_or_none()
    return probe is not None


def _open_round_declares(
    component: str,
    target: type[HealthRoundTarget],
    round_: type[HealthRound],
    task: type[Task],
) -> list[ColumnElement[bool]]:
    """``target``'s round is a PENDING, snapshotted herd-level round that
    declares ``component``."""
    return [
        round_.task_id == target.task_id,
        round_.farm_id == target.farm_id,
        task.id == target.task_id,
        task.farm_id == target.farm_id,
        task.status == TaskStatus.PENDING.value,
        task.animal_id.is_(None),
        task.purchase_batch_id.is_(None),
        round_.required_components.contains([component]),
    ]


def component_settled_clause(
    component: str,
    task_id: ColumnElement[int] | InstrumentedAttribute[int] | int,
    animal_id: ColumnElement[int] | InstrumentedAttribute[int] | int,
) -> ColumnElement[bool]:
    """The list ``task_id`` no longer asks ``animal_id`` for ``component``
    (herd-round-deferrals-and-spacing, D4): its dose is covered there, or the
    one deferral rule deferred it there (a vaccine_deferrals row, of any
    day), or a person's 'Not eligible' or 'No dose owed' recorded on another
    list while this one listed her ended it (ended_by_decision_clause, RI12
    as revised in verification round 3). A settled unit is never 'asked': the
    marks, the young-stock course's still-needed test, the void's askers and
    the round's completion all read this clause, never the coverage alone
    (tests/test_round_asks_census.py). require_round_targets checks coverage
    and decisions: a deferred goat named as given is recorded on her unit."""
    return or_(
        exists().where(
            HealthRoundCoverage.task_id == task_id,
            HealthRoundCoverage.animal_id == animal_id,
            HealthRoundCoverage.component == component,
        ),
        exists().where(
            VaccineDeferral.task_id == task_id,
            VaccineDeferral.animal_id == animal_id,
            VaccineDeferral.programme == component,
        ),
        ended_by_decision_clause(component, task_id, animal_id),
    )


def _round_still_asks(
    component: str,
    target: type[HealthRoundTarget],
    round_: type[HealthRound],
    task: type[Task],
) -> list[ColumnElement[bool]]:
    """``target``'s round is a PENDING, snapshotted herd-level round that has
    not excluded its animal, declares ``component`` and has not settled it
    for the animal yet (component_settled_clause: no coverage of it, no
    deferral row): it still asks the animal for that dose."""
    return [
        *_open_round_declares(component, target, round_, task),
        ~exists().where(
            HealthRoundExclusion.task_id == target.task_id,
            HealthRoundExclusion.animal_id == target.animal_id,
        ),
        ~component_settled_clause(component, target.task_id, target.animal_id),
    ]


def owed_by_another_round_clause(
    component: str,
    *,
    exclude_task_id: int | None,
    young_stock_only: bool,
    since: date | None,
    before: date | None = None,
) -> ColumnElement[bool]:
    """Another open round still asks the animal for ``component``.

    Another PENDING, snapshotted herd-level round lists the animal as a
    target, has not excluded it, declares the component and holds no
    coverage of it for the animal yet. Coverage is kept current by the
    evidence (credit_open_rounds credits every recorded dose to each open
    round that lists the animal), so "owed" means the dose is really still
    to be given. ``young_stock_only`` limits the other rounds to the
    young-stock course's, ``since`` to rounds due on or after that day
    (owing_round_horizon) and ``before`` to rounds due before it.
    """
    target = aliased(HealthRoundTarget)
    other_round = aliased(HealthRound)
    other_task = aliased(Task)
    conditions: list[ColumnElement[bool]] = [
        target.animal_id == Animal.id,
        target.farm_id == Animal.farm_id,
        *_round_still_asks(component, target, other_round, other_task),
    ]
    if exclude_task_id is not None:
        conditions.append(target.task_id != exclude_task_id)
    if since is not None:
        conditions.append(other_task.due_date >= since)
    if before is not None:
        conditions.append(other_task.due_date < before)
    if young_stock_only:
        conditions.append(other_task.title_key.in_(sorted(YOUNG_STOCK_ROUND_KEYS)))
    return exists().where(*conditions)


# herd-round-deferrals-and-spacing (pa-23 part 4, R26): the exclusion kinds
# that end a dose. OTHER (the default) is owed at the next 1st or 15th.
ENDING_EXCLUSION_KINDS: frozenset[str] = frozenset(
    {
        ExclusionKind.NOT_ELIGIBLE.value,
        ExclusionKind.NO_DOSE_OWED.value,
        ExclusionKind.LEFT_THE_HERD.value,
    }
)
# The ending kinds a person records about the goat (R26): the vet's 'Not
# eligible' and the owner's 'No dose owed'. On any VACCINE herd round, owed or
# not, each also waives her owed doses of the round's uncovered vaccines
# that earlier lists left out (owed_doses), so no owed list asks her for them
# again, and ends those vaccines' asks on every other open list that listed
# her when it was recorded (ended_by_decision_clause). LEFT_THE_HERD (written
# by the departure writers on every open round) ends only its own list's
# dose.
WAIVER_EXCLUSION_KINDS: frozenset[str] = frozenset(
    {ExclusionKind.NOT_ELIGIBLE.value, ExclusionKind.NO_DOSE_OWED.value}
)
# require_round_targets' refusal of a goat whose dose of a recorded vaccine a
# person's decision on another list ended (RI12): a stale review, re-review.
ROUND_DECISION_ENDED_DETAIL = (
    "A selected goat was left out of this vaccine by a decision recorded on another list; "
    "review the remaining targets"
)


def _waiver_conditions(
    component: str,
    decision: type[HealthRoundExclusion],
    decided_round: type[HealthRound],
    decided_task: type[Task],
) -> list[ColumnElement[bool]]:
    """``decision`` is a person's decision about the goat's dose of
    ``component`` (herd-vaccines-01-cadence verification round 1): a
    NOT_ELIGIBLE or NO_DOSE_OWED exclusion of her on a VACCINE herd round (no
    animal or purchase batch of its own) that declares the component and
    holds no coverage of it for her there (a vaccine she had there is not what
    the decision was about), in any status. The SQL of the owed rule's waiver
    (_owed_sources' waived_until), read by RI12's decision branch
    (_decision_conditions) and a farm's first rounds' hold
    (standing_decision_clause)."""
    return [
        decision.exclusion_kind.in_(sorted(WAIVER_EXCLUSION_KINDS)),
        decided_round.task_id == decision.task_id,
        decided_round.farm_id == decision.farm_id,
        decided_round.required_components.contains([component]),
        decided_task.id == decision.task_id,
        decided_task.farm_id == decision.farm_id,
        decided_task.category == TaskCategory.VACCINE.value,
        decided_task.animal_id.is_(None),
        decided_task.purchase_batch_id.is_(None),
        ~exists().where(
            HealthRoundCoverage.task_id == decision.task_id,
            HealthRoundCoverage.animal_id == decision.animal_id,
            HealthRoundCoverage.component == component,
        ),
    ]


def _decision_conditions(
    component: str,
    asked: type[HealthRoundTarget],
    decision: type[HealthRoundExclusion],
    decided_round: type[HealthRound],
    decided_task: type[Task],
) -> list[ColumnElement[bool]]:
    """``decision`` is a person's decision that ended ``asked``'s ask for
    ``component`` (RI12 as revised in verification round 3): a waiver of the
    same goat on another list (_waiver_conditions: a NOT_ELIGIBLE or
    NO_DOSE_OWED exclusion on a VACCINE herd round declaring the component,
    with no coverage of it for her there), recorded at or after ``asked``
    took her in."""
    return [
        decision.farm_id == asked.farm_id,
        decision.animal_id == asked.animal_id,
        decision.task_id != asked.task_id,
        decision.recorded_at >= asked.added_at,
        *_waiver_conditions(component, decision, decided_round, decided_task),
    ]


def standing_decision_clause(component: str) -> ColumnElement[bool]:
    """A person's decision about the animal's dose of ``component`` still
    stands (herd-vaccines-01-cadence verification round 1): a 'Not eligible'
    or 'No dose owed' of hers on a vaccine list, for a vaccine she had no
    coverage of there (_waiver_conditions, the owed rule's waiver), in any
    status, after whose recording no VACCINE herd round declaring the
    component took her in. RI12: a list that takes her in after the decision
    asks again (the 15 December round, a round the farm declares, the owner's
    add by hand, a kids' round). A farm's first PPR or Goat Pox round is never
    that list: it leaves her to them (first_round_hold_clause). Correlated to
    ``Animal``."""
    decision = aliased(HealthRoundExclusion, name="standing_decision")
    decided_round = aliased(HealthRound, name="standing_decision_round")
    decided_task = aliased(Task, name="standing_decision_task")
    later = aliased(HealthRoundTarget, name="after_decision_target")
    later_round = aliased(HealthRound, name="after_decision_round")
    later_task = aliased(Task, name="after_decision_task")
    return exists().where(
        decision.animal_id == Animal.id,
        decision.farm_id == Animal.farm_id,
        *_waiver_conditions(component, decision, decided_round, decided_task),
        ~exists().where(
            later.animal_id == decision.animal_id,
            later.farm_id == decision.farm_id,
            later.added_at > decision.recorded_at,
            later_round.task_id == later.task_id,
            later_round.farm_id == later.farm_id,
            later_round.required_components.contains([component]),
            later_task.id == later.task_id,
            later_task.farm_id == later.farm_id,
            later_task.category == TaskCategory.VACCINE.value,
            later_task.animal_id.is_(None),
            later_task.purchase_batch_id.is_(None),
        ),
    )


def ended_by_decision_clause(
    component: str,
    task_id: ColumnElement[int] | InstrumentedAttribute[int] | int,
    animal_id: ColumnElement[int] | InstrumentedAttribute[int] | int,
    *,
    as_of: ColumnElement[datetime] | InstrumentedAttribute[datetime] | datetime | None = None,
) -> ColumnElement[bool]:
    """A person's 'Not eligible' or 'No dose owed', recorded on another
    vaccine list after ``task_id`` took ``animal_id`` in, ended that list's
    ask for ``component`` (RI12 as revised in verification round 3,
    _decision_conditions). One decision stops every open list that asked
    her for the vaccines it covers, wherever it is recorded, an owed list or
    not, and only those: a combined ET + TT list given an ET decision keeps
    asking her tetanus, and a list that takes her in after the decision asks
    again. Her owed doses of those vaccines are waived as well
    (owed_doses). With ``as_of``, only a decision recorded at or before it
    counts: the ask had already ended then (verification round 4: a crew's
    'not found' exclusion on such a list owes nothing for that vaccine,
    _exclusions_on_ended_asks)."""
    asked = aliased(HealthRoundTarget)
    decision = aliased(HealthRoundExclusion)
    decided_round = aliased(HealthRound)
    decided_task = aliased(Task)
    conditions = [
        asked.task_id == task_id,
        asked.animal_id == animal_id,
        *_decision_conditions(component, asked, decision, decided_round, decided_task),
    ]
    if as_of is not None:
        conditions.append(decision.recorded_at <= as_of)
    return exists().where(*conditions)


def excluded_by_open_round_clause(component: str) -> ColumnElement[bool]:
    """An open round that declares ``component`` has excluded the animal (hfu-09).

    A PENDING, snapshotted herd-level round lists the animal as a target,
    declares the component and holds an exclusion of the animal of a kind
    that ends the dose (herd-round-deferrals-and-spacing: NOT_ELIGIBLE,
    NO_DOSE_OWED, LEFT_THE_HERD; an OTHER exclusion is owed at the next
    session, so the void sees it as asked), or whose ask of the component a
    person's 'Not eligible' or 'No dose owed' on another list ended (RI12:
    ended_by_decision_clause, the same decision carried to every open list).
    That round decided the animal is not dosed now, so a void's catch-up does
    not put the same vaccine on a new duty past it; it reports the gap
    instead. The counterpart of owed_by_another_round_clause, which skips an
    excluded target.
    """
    target = aliased(HealthRoundTarget)
    other_round = aliased(HealthRound)
    other_task = aliased(Task)
    return exists().where(
        target.animal_id == Animal.id,
        target.farm_id == Animal.farm_id,
        *_open_round_declares(component, target, other_round, other_task),
        or_(
            exists().where(
                HealthRoundExclusion.task_id == target.task_id,
                HealthRoundExclusion.animal_id == target.animal_id,
                # herd-round-deferrals-and-spacing (pa-23 part 4): only an
                # exclusion that ends the dose; an OTHER exclusion owes it at
                # the next session, so it is asked.
                HealthRoundExclusion.exclusion_kind.in_(sorted(ENDING_EXCLUSION_KINDS)),
            ),
            ended_by_decision_clause(component, target.task_id, target.animal_id),
        ),
    )


async def owed_by_batch_protocol_ids(
    db: AsyncSession,
    farm_id: int,
    component: str,
    animal_ids: Sequence[int],
    business_day: date,
) -> set[int]:
    """Which of ``animal_ids`` a pending duty of their purchase batch's
    quarantine protocol will still dose with ``component`` (hfu-09).

    An ACTIVE animal still in batch quarantine (in_batch_quarantine_clause)
    whose batch holds a PENDING VACCINE or DEWORMING duty that gives the
    component (programmes_given_by_task: an ET + TT step gives ET and TT),
    unless hfu-17 leaves her out of that duty: a single-programme
    duty leaves out the animals that already had its vaccine since arrival
    (batch_duty_doses, read as the duty's review reads it on
    ``business_day``). The day-4 ET + TT dose 1 keeps everyone listed.
    Such a duty doses her on its day, after the arrival rest, so a void must
    not also put the vaccine on a catch-up due today.
    """
    ids = sorted(set(animal_ids))
    if not ids:
        return set()
    members = (
        await db.execute(
            select(Animal.id, Animal.purchase_batch_id).where(
                Animal.farm_id == farm_id,
                Animal.id.in_(ids),
                Animal.status == AnimalStatus.ACTIVE.value,
                in_batch_quarantine_clause(),
            )
        )
    ).all()
    if not members:
        return set()
    batches: dict[int, list[int]] = {}
    for animal_id, batch_id in members:
        batches.setdefault(int(batch_id), []).append(int(animal_id))
    duties = (
        await db.execute(
            select(Task)
            .where(
                Task.farm_id == farm_id,
                Task.purchase_batch_id.in_(sorted(batches)),
                Task.animal_id.is_(None),
                Task.status == TaskStatus.PENDING.value,
                Task.category.in_((TaskCategory.VACCINE.value, TaskCategory.DEWORMING.value)),
            )
            .order_by(Task.purchase_batch_id, Task.id)
        )
    ).scalars()
    from .quarantine_steps import batch_duty_list, quarantine_goats

    owed: set[int] = set()
    goats_of: dict[int, list[Animal]] = {}
    for duty in duties:
        if component not in programmes_given_by_task(duty.title, duty.category):
            continue
        batch_id = int(duty.purchase_batch_id or 0)
        listed = batches[batch_id]
        if batch_id not in goats_of:
            goats_of[batch_id] = await quarantine_goats(db, farm_id, batch_id)
        # quarantine-v2 (I3): the step's own list (its scope, ages, boosters
        # and doses since arrival), judged on the day it doses her.
        duty_list = await batch_duty_list(
            db, duty, goats_of[batch_id], max(business_day, duty.due_date)
        )
        owed.update(animal_id for animal_id in listed if animal_id in duty_list.listed_ids)
    return owed


async def batch_protocol_gives_ids(
    db: AsyncSession, farm_id: int, component: str, animal_ids: Sequence[int]
) -> tuple[set[int], set[int]]:
    """(in quarantine, given): which of ``animal_ids`` are ACTIVE in batch
    quarantine, and which of those have a duty of their batch, of any status,
    that gives ``component`` (programmes_given_by_task, hfu-09)."""
    ids = sorted(set(animal_ids))
    if not ids:
        return set(), set()
    members = (
        await db.execute(
            select(Animal.id, Animal.purchase_batch_id).where(
                Animal.farm_id == farm_id,
                Animal.id.in_(ids),
                Animal.status == AnimalStatus.ACTIVE.value,
                in_batch_quarantine_clause(),
            )
        )
    ).all()
    if not members:
        return set(), set()
    batch_ids = sorted({int(batch_id) for _animal, batch_id in members})
    giving = {
        int(batch_id)
        for batch_id, title, category in (
            await db.execute(
                select(Task.purchase_batch_id, Task.title, Task.category).where(
                    Task.farm_id == farm_id,
                    Task.purchase_batch_id.in_(batch_ids),
                    Task.animal_id.is_(None),
                    Task.category.in_((TaskCategory.VACCINE.value, TaskCategory.DEWORMING.value)),
                )
            )
        ).all()
        if component in programmes_given_by_task(title, category)
    }
    quarantined = {int(animal_id) for animal_id, _batch in members}
    return quarantined, {
        int(animal_id) for animal_id, batch_id in members if int(batch_id) in giving
    }


@dataclass(frozen=True)
class RoundAsk:
    """Another open duty that still asks one animal for one component.

    ``kind`` is "round" for another open herd round (hfu-04) and "batch" for
    the animal's own purchase-batch protocol duty (hfu-17, batch_duties_asking),
    which carries its ``due_date``; ``combined`` marks a batch duty whose
    product also gives tetanus (the quarantine ET + TT steps).
    """

    task_id: int
    title_key: str | None
    title_args: dict[str, Any]
    title: str
    component: str
    kind: Literal["round", "batch"] = "round"
    due_date: date | None = None
    combined: bool = False


async def other_rounds_asking(
    db: AsyncSession,
    round_: HealthRound,
    animal_ids: Sequence[int],
    components: Sequence[str] | None = None,
) -> dict[int, list[RoundAsk]]:
    """The other open rounds that ask these targets for a dose this round asks too (hfu-04).

    For each animal in ``animal_ids`` (targets of ``round_``) and each of the
    round's components it still lacks here (``components`` narrows them; the
    animal is not excluded here and holds no coverage of the component
    here), every other round that still asks the animal for that component,
    by the conditions of owed_by_another_round_clause: a PENDING herd-level
    round that lists it, has not excluded it, declares the component and
    holds no coverage of it. Until either round records the dose
    (credit_open_rounds then covers the other), the same vaccine is asked
    twice: the panel and the pen review say so, so it is given once.

    One set-based statement for the whole page (a UNION ALL branch per
    component), ordered by animal, this round's component order, then the
    other round's due date and id.
    """
    wanted = [
        name for name in round_.required_components if components is None or name in components
    ]
    ids = sorted(set(animal_ids))
    if not ids or not wanted:
        return {}
    branches = []
    for position, component in enumerate(wanted):
        target = aliased(HealthRoundTarget)
        other_round = aliased(HealthRound)
        other_task = aliased(Task)
        branches.append(
            select(
                target.animal_id.label("animal_id"),
                literal(position, Integer).label("position"),
                literal(component, Text).label("component"),
                other_task.id.label("task_id"),
            ).where(
                target.farm_id == round_.farm_id,
                target.animal_id.in_(ids),
                target.task_id != round_.task_id,
                *_round_still_asks(component, target, other_round, other_task),
                # Still lacking here: not excluded, not yet settled (covered or
                # deferred: herd-round-deferrals-and-spacing).
                ~exists().where(
                    HealthRoundExclusion.task_id == round_.task_id,
                    HealthRoundExclusion.animal_id == target.animal_id,
                ),
                ~component_settled_clause(component, round_.task_id, target.animal_id),
            )
        )
    asks = (branches[0] if len(branches) == 1 else union_all(*branches)).subquery("asks")
    rows = await db.execute(
        select(
            asks.c.animal_id,
            asks.c.component,
            Task.id,
            Task.title_key,
            Task.title_args,
            Task.title,
        )
        .join(Task, Task.id == asks.c.task_id)
        .order_by(asks.c.animal_id, asks.c.position, Task.due_date, Task.id)
    )
    found: dict[int, list[RoundAsk]] = {}
    for animal_id, component, task_id, title_key, title_args, title in rows.all():
        found.setdefault(animal_id, []).append(
            RoundAsk(
                task_id=task_id,
                title_key=title_key,
                title_args=dict(title_args or {}),
                title=title,
                component=component,
            )
        )
    return found


async def batch_duties_asking(
    db: AsyncSession,
    round_: HealthRound,
    animal_ids: Sequence[int],
    components: Sequence[str] | None = None,
) -> dict[int, list[RoundAsk]]:
    """The batch protocol duties that also give these targets a dose this round asks (hfu-17).

    A purchase-batch animal still in quarantine joins a herd round only on
    the vet's order (hfu-04), and its batch's protocol duties still list it:
    protocol v2's drench, ET + TT, PPR, Goat Pox and FMD steps are recorded
    for the batch's ACTIVE QUARANTINE set.
    other_rounds_asking never names them (they are not herd rounds), so the
    crew had nothing to tell them the same vaccine is asked twice.

    For each animal in ``animal_ids`` (targets of ``round_``) that is ACTIVE,
    in QUARANTINE and in a purchase batch, every PENDING VACCINE or DEWORMING
    duty of that batch whose programme (template_names_for_task) is one of the
    round's components (``components`` narrows them) the animal still lacks
    here: not excluded here, no coverage of it here. ``combined`` marks a
    duty whose product also gives tetanus (title_gives_tetanus): its dose is
    not the round's ET dose, so the vet decides. Once the round records the
    dose, the duty's review leaves the animal out (batch_duty_doses), except
    for an ET + Tetanus duty, which keeps it and marks it.

    One set-based statement for the whole page, ordered by animal, this
    round's component order, then the duty's due date and id.
    """
    wanted = [
        name for name in round_.required_components if components is None or name in components
    ]
    ids = sorted(set(animal_ids))
    if not ids or not wanted:
        return {}
    # Settled here (herd-round-deferrals-and-spacing, D4): covered, or
    # deferred by the one deferral rule.
    covered_here = (
        select(func.array_agg(HealthRoundCoverage.component))
        .where(
            HealthRoundCoverage.task_id == round_.task_id,
            HealthRoundCoverage.animal_id == HealthRoundTarget.animal_id,
        )
        .correlate(HealthRoundTarget)
        .scalar_subquery()
    )
    deferred_here = (
        select(func.array_agg(VaccineDeferral.programme))
        .where(
            VaccineDeferral.task_id == round_.task_id,
            VaccineDeferral.animal_id == HealthRoundTarget.animal_id,
        )
        .correlate(HealthRoundTarget)
        .scalar_subquery()
    )
    rows = await db.execute(
        select(
            HealthRoundTarget.animal_id,
            covered_here,
            deferred_here,
            Task.id,
            Task.title_key,
            Task.title_args,
            Task.title,
            Task.category,
            Task.due_date,
        )
        .select_from(HealthRoundTarget)
        .join(
            Animal,
            and_(
                Animal.id == HealthRoundTarget.animal_id,
                Animal.farm_id == HealthRoundTarget.farm_id,
            ),
        )
        .join(
            Task,
            and_(
                Task.farm_id == Animal.farm_id, Task.purchase_batch_id == Animal.purchase_batch_id
            ),
        )
        .where(
            HealthRoundTarget.task_id == round_.task_id,
            HealthRoundTarget.farm_id == round_.farm_id,
            HealthRoundTarget.animal_id.in_(ids),
            Animal.status == AnimalStatus.ACTIVE.value,
            in_batch_quarantine_clause(),
            Task.status == TaskStatus.PENDING.value,
            Task.category.in_((TaskCategory.VACCINE.value, TaskCategory.DEWORMING.value)),
            ~exists().where(
                HealthRoundExclusion.task_id == round_.task_id,
                HealthRoundExclusion.animal_id == HealthRoundTarget.animal_id,
            ),
        )
        .order_by(HealthRoundTarget.animal_id, Task.due_date, Task.id)
    )
    position = {name: index for index, name in enumerate(wanted)}
    found: dict[int, list[tuple[int, date, int, RoundAsk]]] = {}
    fetched = rows.all()
    # quarantine-v2: a step asks only the goats its own list holds (a goat
    # list's, a booster's due goats, those of valid age; batch_duty_list).
    from .quarantine_steps import batch_duty_list, quarantine_goats

    step_lists: dict[int, set[int]] = {}
    goats_of: dict[int, list[Animal]] = {}
    farm_row = await db.get(Farm, round_.farm_id)
    business_day = today(farm_row.timezone if farm_row is not None else "Asia/Kolkata")
    for task_id in sorted({row[3] for row in fetched}):
        duty = await db.get(Task, task_id)
        if duty is None or duty.purchase_batch_id is None:
            continue
        if duty.purchase_batch_id not in goats_of:
            goats_of[duty.purchase_batch_id] = await quarantine_goats(
                db, round_.farm_id, duty.purchase_batch_id
            )
        listed_now = await batch_duty_list(
            db, duty, goats_of[duty.purchase_batch_id], max(business_day, duty.due_date)
        )
        step_lists[task_id] = set(listed_now.listed_ids)
    for (
        animal_id,
        covered,
        deferred,
        task_id,
        title_key,
        title_args,
        title,
        category,
        due_date,
    ) in fetched:
        if animal_id not in step_lists.get(task_id, set()):
            continue
        lacking = set(wanted) - set(covered or ()) - set(deferred or ())
        combined = title_gives_tetanus(title)
        for component in template_names_for_task(title, category):
            if component not in lacking:
                continue
            found.setdefault(animal_id, []).append(
                (
                    position[component],
                    due_date,
                    task_id,
                    RoundAsk(
                        task_id=task_id,
                        title_key=title_key,
                        title_args=dict(title_args or {}),
                        title=title,
                        component=component,
                        kind="batch",
                        due_date=due_date,
                        combined=combined,
                    ),
                )
            )
    return {
        animal_id: [item[3] for item in sorted(items, key=lambda item: item[:3])]
        for animal_id, items in found.items()
    }


@dataclass(frozen=True)
class BatchDutyDose:
    """A batch animal's latest dose of a protocol duty's vaccine since arrival."""

    animal_id: int
    animal_tag: str
    component: str
    date: date


def batch_duty_programmes(title: str, category: str) -> tuple[tuple[str, ...], bool]:
    """A batch protocol duty's programmes (template_names_for_task), and
    whether its product also gives tetanus (the quarantine ET + TT steps)."""
    if category not in (TaskCategory.VACCINE.value, TaskCategory.DEWORMING.value):
        return (), False
    return template_names_for_task(title, category), title_gives_tetanus(title)


async def batch_duty_doses(
    db: AsyncSession,
    *,
    farm_id: int,
    purchase_batch_id: int,
    templates: Sequence[str],
    review_day: date,
    animal_ids: Sequence[int] | None = None,
) -> list[BatchDutyDose]:
    """The batch's animals a protocol duty would dose that already had its vaccine (hfu-17).

    The batch's ACTIVE QUARANTINE animals (``animal_ids`` narrows them: the
    writer passes its locked quarantine set) with a HealthEvent of type
    VACCINE or DEWORMING linked to one of the duty's ``templates``
    (batch_duty_programmes), dated from the batch's purchase date through
    ``review_day``: a dose the vet ordered through a herd round (hfu-04), or
    one recorded per animal at a camp. The seller's dose, dated before the
    purchase, never counts: the protocol gives its own. No such event is
    linked to the duty itself, because recording the duty completes it in
    the same transaction. One row per animal and programme, with the latest
    such dose's date, in animal-id order.

    For a single-programme duty (deworming, PPR, Goat Pox, FMD) the review
    and the writer leave these animals out, so the dose is not given twice
    or recorded falsely. For the ET + Tetanus duty they stay listed and are
    marked: the herd's ET dose gave no tetanus, and the vet decides.

    Live records only (hfu-09): a voided dose was never given, so the duty
    lists the animal again.
    """
    if not templates:
        return []
    narrowed = [Animal.id.in_(sorted(set(animal_ids)))] if animal_ids is not None else []
    rows = await db.execute(
        select(Animal.id, Animal.tag_number, VaccineTemplate.name, func.max(HealthEvent.date))
        .select_from(HealthEvent)
        .join(
            Animal,
            and_(Animal.id == HealthEvent.animal_id, Animal.farm_id == HealthEvent.farm_id),
        )
        .join(
            PurchaseBatch,
            and_(
                PurchaseBatch.id == Animal.purchase_batch_id,
                PurchaseBatch.farm_id == Animal.farm_id,
            ),
        )
        .join(VaccineTemplate, VaccineTemplate.id == HealthEvent.schedule_template_id)
        .where(
            HealthEvent.farm_id == farm_id,
            Animal.farm_id == farm_id,
            Animal.purchase_batch_id == purchase_batch_id,
            Animal.status == AnimalStatus.ACTIVE.value,
            Animal.current_bucket == Bucket.QUARANTINE.value,
            *narrowed,
            HealthEvent.type.in_((HealthEventType.VACCINE.value, HealthEventType.DEWORMING.value)),
            VaccineTemplate.name.in_(list(templates)),
            HealthEvent.date >= PurchaseBatch.date,
            HealthEvent.date <= review_day,
            # quarantine-v2 (R9 (2)): a seller's dose never counts toward a
            # protocol duty, whatever its date (it may be on the purchase day).
            HealthEvent.given_before_purchase.is_(False),
            live_health_event(),
        )
        .group_by(Animal.id, Animal.tag_number, VaccineTemplate.name)
        .order_by(Animal.id, VaccineTemplate.name)
    )
    return [
        BatchDutyDose(animal_id=animal_id, animal_tag=tag, component=component, date=dose_day)
        for animal_id, tag, component, dose_day in rows.all()
    ]


def batch_duty_dose_templates(templates: Sequence[str], combined: bool) -> tuple[str, ...]:
    """The programmes whose doses since arrival a batch duty's review reports
    (batch_duty_doses): the duty's own, and for an ET + TT step
    (``combined``) also the pre-kidding ET + TT (health-fu-03). A pregnant
    arrival's pre-kidding dose gave her ET and tetanus, so the duty keeps her
    listed and marks her "had pre-kidding ET + TT on <date>", as it marks a
    herd round's ET dose (hfu-17); the record route refuses a second ET dose
    within ET_REPEAT_WINDOW_DAYS unmarked."""
    if combined and ET_TEMPLATE in templates:
        return (*templates, PRE_KIDDING_ET_TEMPLATE)
    return tuple(templates)


# health-fu-03: the pregnancy marks on a dosing list (the batch duty review,
# and a herd round's read and pen review). Nobody is left out: the marks say
# what to give instead or to watch, and a herd round's exclusion with a
# reason works as before. NO_BENZIMIDAZOLE is the wire name of the "no
# albendazole" mark (health-07 renamed its rule, not the API value: the
# fenbendazole the mark now names is a benzimidazole too).
PregnancyNoteKind = Literal["NO_BENZIMIDAZOLE", "LIVE_VACCINE", "PRE_KIDDING_ET"]
PREGNANCY_NOTE_KINDS: tuple[PregnancyNoteKind, ...] = (
    "NO_BENZIMIDAZOLE",
    "LIVE_VACCINE",
    "PRE_KIDDING_ET",
)
# Albendazole is labelled against use in early pregnancy: a doe below this
# gestation day on the dose day is marked on the quarantine's day-4
# deworming and every herd deworming round (register H07-VALUES: the US and
# Maryland labels give 30 and 45 days). health-07 also marks every female 6
# months or older in BREEDING, where the bucks run with the does and a
# pregnancy may be unrecorded; the mark names fenbendazole with the farm's
# second drench drug in its place. The medicine register (medicine-register)
# built the farm rule as its ALBENDAZOLE_FEMALE caution: no albendazole for a
# female 6 months or older, of unknown age, in an open pregnancy or in
# quarantine (services/medicines.medicine_cautions). This mark stays as its
# backstop on the pen and batch reviews.
NO_ALBENDAZOLE_BEFORE_GESTATION_DAY = 45
# A female this old in BREEDING may be in kid (MSD: puberty in does at 6-8
# months).
NO_ALBENDAZOLE_BREEDING_FEMALE_MIN_AGE_MONTHS = 6
# The quarantine protocol's live vaccines (day-11 PPR and Goat Pox,
# LIVE_VACCINE_PROGRAMMES of services/vaccine_course): a pregnant doe is
# marked at any gestation day.
_PRE_KIDDING_KEYS = ("pre_kidding_vaccine", "pre_kidding_vaccine_booster")


@dataclass(frozen=True)
class PregnancyNote:
    """One pregnancy mark on one listed animal (health-fu-03).

    ``gestation_day`` is the doe's day of an open pregnancy on the dose day,
    or None on a NO_BENZIMIDAZOLE mark for a female in BREEDING with no
    pregnancy recorded (health-07: she may be in kid). ``due_date`` is the
    pending pre-kidding ET + TT duty's date on a PRE_KIDDING_ET mark, else
    None.
    """

    animal_id: int
    animal_tag: str
    gestation_day: int | None
    kind: PregnancyNoteKind
    due_date: date | None = None


# The quarantine fluke drench (triclabendazole): no NO_BENZIMIDAZOLE mark.
FLUKE_DRENCH_STEP_KEY = "quarantine_fluke_drench"


def pregnancy_note_kinds(
    programmes: Sequence[str], *, batch_duty: bool, step_key: str | None = None
) -> frozenset[PregnancyNoteKind]:
    """The marks a dosing list of these programmes carries (health-fu-03).

    NO_BENZIMIDAZOLE (no albendazole) on any deworming list (the
    quarantine's four-drug drench steps, whose fenbendazole is never given
    alone, and every herd deworming round), except the quarantine fluke
    drench (``step_key`` quarantine_fluke_drench: triclabendazole, which the
    mark would steer the crew away from towards a benzimidazole that is no
    flukicide; quarantine-v2 round A, repair 1); PRE_KIDDING_ET on any list
    giving ET: the batch's day-4 and day-25 ET + TT, and a herd round's ET (the
    May ET round, an ET booster and repeat round), which can come days before a
    doe's pre-kidding ET + TT. herd-round-deferrals-and-spacing (R13):
    LIVE_VACCINE is no longer emitted; the one deferral rule leaves a doe that
    may be in kid off the live vaccines' lists instead (the wire value stays
    for old servers). ``batch_duty`` is kept for the callers.
    """
    del batch_duty
    kinds: set[PregnancyNoteKind] = set()
    if "Deworming" in programmes and step_key != FLUKE_DRENCH_STEP_KEY:
        kinds.add("NO_BENZIMIDAZOLE")
    if ET_TEMPLATE in programmes:
        kinds.add("PRE_KIDDING_ET")
    return frozenset(kinds)


async def _breeding_females(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], on: date
) -> set[int]:
    """The listed animals that are females in BREEDING, 6 months or older on
    ``on`` (or of unknown age): they run with the bucks (health-07)."""
    if not animal_ids:
        return set()
    oldest_dob = add_months(on, -NO_ALBENDAZOLE_BREEDING_FEMALE_MIN_AGE_MONTHS)
    dob = func.coalesce(Animal.date_of_birth, Animal.estimated_dob)
    rows = await db.execute(
        select(Animal.id).where(
            Animal.farm_id == farm_id,
            Animal.id.in_(sorted(set(animal_ids))),
            Animal.sex == "F",
            Animal.current_bucket == Bucket.BREEDING.value,
            or_(dob.is_(None), dob <= oldest_dob),
        )
    )
    return {int(animal_id) for animal_id in rows.scalars()}


async def pregnancy_notes(
    db: AsyncSession,
    *,
    farm_id: int,
    animals: Sequence[tuple[int, str]],
    kinds: frozenset[PregnancyNoteKind],
    on: date,
) -> list[PregnancyNote]:
    """The pregnancy marks of these listed animals (id, tag) on dose day ``on``.

    Does with an open pregnancy on ``on`` (services/breeding.
    open_pregnancy_days, estimated service dates included), and for the
    no-albendazole mark the females in BREEDING too:

    - NO_BENZIMIDAZOLE: below NO_ALBENDAZOLE_BEFORE_GESTATION_DAY, or a
      female 6 months or older in BREEDING at any day (gestation day None
      when she has no open pregnancy);
    - LIVE_VACCINE: at any gestation day;
    - PRE_KIDDING_ET: with a PENDING pre-kidding ET + TT duty (or its
      booster) due within ET_REPEAT_WINDOW_DAYS of ``on``, either side, or
      overdue (an open duty can still be given any day now); the note
      carries the earliest such duty's date.

    In animal order (as given), then kind order. At most three statements.
    """
    if not kinds or not animals:
        return []
    days = await open_pregnancy_days(db, farm_id, [animal_id for animal_id, _tag in animals], on)
    breeding = (
        await _breeding_females(db, farm_id, [animal_id for animal_id, _tag in animals], on)
        if "NO_BENZIMIDAZOLE" in kinds
        else set()
    )
    if not days and not breeding:
        return []
    pre_kidding: dict[int, date] = {}
    if "PRE_KIDDING_ET" in kinds and days:
        rows = await db.execute(
            select(Task.animal_id, func.min(Task.due_date))
            .where(
                Task.farm_id == farm_id,
                Task.animal_id.in_(sorted(days)),
                Task.status == TaskStatus.PENDING.value,
                Task.category == TaskCategory.VACCINE.value,
                or_(
                    Task.title_key.in_(_PRE_KIDDING_KEYS),
                    and_(
                        Task.title_key.is_(None),
                        Task.title.startswith(PRE_KIDDING_VACCINE_TITLE, autoescape=True),
                    ),
                ),
                Task.due_date <= on + timedelta(days=ET_REPEAT_WINDOW_DAYS),
            )
            .group_by(Task.animal_id)
        )
        pre_kidding = {animal_id: due for animal_id, due in rows.all() if animal_id is not None}
    notes: list[PregnancyNote] = []
    for animal_id, tag in animals:
        gestation_day = days.get(animal_id)
        if gestation_day is None and animal_id not in breeding:
            continue
        for kind in PREGNANCY_NOTE_KINDS:
            if kind not in kinds:
                continue
            due: date | None = None
            if kind == "NO_BENZIMIDAZOLE":
                early = (
                    gestation_day is not None
                    and gestation_day < NO_ALBENDAZOLE_BEFORE_GESTATION_DAY
                )
                if not early and animal_id not in breeding:
                    continue
            elif gestation_day is None:
                continue
            elif kind == "PRE_KIDDING_ET":
                due = pre_kidding.get(animal_id)
                if due is None:
                    continue
            notes.append(
                PregnancyNote(
                    animal_id=animal_id,
                    animal_tag=tag,
                    gestation_day=gestation_day,
                    kind=kind,
                    due_date=due,
                )
            )
    return notes


@dataclass(frozen=True)
class QuarantineCatchUp:
    """A catch-up round's server-owned identity: its batch and source rounds."""

    batch_id: int
    source_task_ids: tuple[int, ...]


@dataclass(frozen=True)
class VoidCatchUp:
    """A void catch-up round's server-owned identity (hfu-09).

    ``animal_ids``: the only animals it asks. ``herd_components``: the
    components it asks by the herd rule, each judged as the closed herd
    round that lost the dose judged the animal on the day it took her in,
    ``herd_anchors[component]`` (ISO date); every other component is asked
    by the animal's own schedule. The void decided with exactly this rule and
    day, and the round credits with them (catch_up_pair_standing).
    """

    animal_ids: tuple[int, ...]
    herd_components: tuple[str, ...]
    herd_anchors: tuple[tuple[str, date], ...]

    def anchor_of(self, component: str) -> date | None:
        return dict(self.herd_anchors).get(component)


def _iso_date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def void_catch_up_of(title_args: object) -> VoidCatchUp | None:
    """The animals and per-component rule a void catch-up round's args declare.

    ``None`` when they are malformed: components not a non-empty list of
    distinct names; animal_ids not a non-empty list of distinct positive
    int4 ids, or more than MAX_BATCH_COUNT; herd_components not a list of
    distinct names among the components; herd_anchors not an object whose
    keys are exactly the herd components and whose values are ISO dates on
    or before due_date; due_date not an ISO date; source_event_ids not a
    non-empty list of positive int4 ids.
    """
    if not isinstance(title_args, dict):
        return None
    components = server_owned_components(title_args)
    if not components or len(set(components)) != len(components):
        return None
    due = _iso_date(title_args.get("due_date"))
    if due is None:
        return None
    raw_ids = title_args.get("animal_ids")
    if not isinstance(raw_ids, list) or not raw_ids or len(raw_ids) > MAX_BATCH_COUNT:
        return None
    animal_ids = [_whole_id(item) for item in raw_ids]
    if None in animal_ids or len(set(animal_ids)) != len(animal_ids):
        return None
    raw_sources = title_args.get("source_event_ids")
    if not isinstance(raw_sources, list) or not raw_sources:
        return None
    if any(_whole_id(item) is None for item in raw_sources):
        return None
    raw_herd = title_args.get("herd_components", [])
    if not isinstance(raw_herd, list) or not all(isinstance(item, str) for item in raw_herd):
        return None
    if len(set(raw_herd)) != len(raw_herd) or not set(raw_herd) <= set(components):
        return None
    raw_anchors = title_args.get("herd_anchors", {})
    if not isinstance(raw_anchors, dict) or set(raw_anchors) != set(raw_herd):
        return None
    anchors: list[tuple[str, date]] = []
    for component in sorted(raw_herd):
        anchor = _iso_date(raw_anchors[component])
        if anchor is None or anchor > due:
            return None
        anchors.append((component, anchor))
    return VoidCatchUp(
        tuple(sorted(item for item in animal_ids if item is not None)),
        tuple(sorted(raw_herd)),
        tuple(anchors),
    )


@dataclass(frozen=True)
class FirstRound:
    """herd-vaccines-01-cadence (register Q17, CAL-GOAT-POX): a farm's first
    PPR or Goat Pox round, issued at a vaccination session until the farm's
    first 15 December round of the programme (services/cadence
    _ensure_first_rounds): its programme and its title key
    (herd_series.FIRST_ROUND_KEYS)."""

    programme: str
    key: str


@dataclass(frozen=True)
class OwedSession:
    """An owed-dose round's server-owned identity: its session day (a 1st or
    15th, or a Bakrid catch-up day), its vaccines, the animals it lists, its
    part (for more animals than one list holds) and the festival whose
    catch-up it is (or None)."""

    session: date
    components: tuple[str, ...]
    animal_ids: tuple[int, ...]
    part: int
    festival: date | None


def owed_session_of(title_args: object) -> OwedSession | None:
    """The identity an owed round's args declare, or None when malformed."""
    if not isinstance(title_args, dict):
        return None
    components = server_owned_components(title_args)
    if not components or len(set(components)) != len(components):
        return None
    session = _iso_date(title_args.get("session"))
    due = _iso_date(title_args.get("due_date"))
    if session is None or due is None:
        return None
    raw_ids = title_args.get("animal_ids")
    if not isinstance(raw_ids, list) or not raw_ids or len(raw_ids) > MAX_BATCH_COUNT:
        return None
    animal_ids = [_whole_id(item) for item in raw_ids]
    if None in animal_ids or len(set(animal_ids)) != len(animal_ids):
        return None
    part = _whole_id(title_args.get("part", 1))
    if part is None:
        return None
    raw_festival = title_args.get("festival")
    festival = _iso_date(raw_festival) if raw_festival is not None else None
    if raw_festival is not None and festival is None:
        return None
    return OwedSession(
        session,
        components,
        tuple(sorted(item for item in animal_ids if item is not None)),
        part,
        festival,
    )


def _first_round_listing(
    first_round: FirstRound, *, exclude_task_id: int | None
) -> ColumnElement[bool]:
    """Her latest listing on a farm's first round of the programme (by
    added_at, then task id; the round ``exclude_task_id``'s own never counts)
    is on a round nobody skipped (herd-vaccines-01-cadence verification
    round 1): that round holds her, and asks, owes or ended her dose there. A
    later listing (the next session's after a skip, or the owner's add by
    hand) is the newer word: an earlier round never holds her past it."""
    earlier = aliased(HealthRoundTarget, name="earlier_first_target")
    earlier_task = aliased(Task, name="earlier_first_round")
    later = aliased(HealthRoundTarget, name="later_first_target")
    later_task = aliased(Task, name="later_first_round")
    conditions: list[ColumnElement[bool]] = [
        earlier.animal_id == Animal.id,
        earlier.farm_id == Animal.farm_id,
        earlier_task.id == earlier.task_id,
        earlier_task.farm_id == earlier.farm_id,
        earlier_task.title_key == first_round.key,
        earlier_task.category == TaskCategory.VACCINE.value,
        earlier_task.animal_id.is_(None),
        earlier_task.purchase_batch_id.is_(None),
        earlier_task.status != TaskStatus.SKIPPED.value,
    ]
    later_conditions: list[ColumnElement[bool]] = [
        later.animal_id == earlier.animal_id,
        later.farm_id == earlier.farm_id,
        later.task_id != earlier.task_id,
        or_(
            later.added_at > earlier.added_at,
            and_(later.added_at == earlier.added_at, later.task_id > earlier.task_id),
        ),
        later_task.id == later.task_id,
        later_task.farm_id == later.farm_id,
        later_task.title_key == first_round.key,
        later_task.category == TaskCategory.VACCINE.value,
        later_task.animal_id.is_(None),
        later_task.purchase_batch_id.is_(None),
    ]
    if exclude_task_id is not None:
        conditions.append(earlier.task_id != exclude_task_id)
        later_conditions.append(later.task_id != exclude_task_id)
    conditions.append(~exists().where(*later_conditions))
    return exists().where(*conditions)


def first_round_hold_clause(
    first_round: FirstRound, *, exclude_task_id: int | None
) -> ColumnElement[bool]:
    """The first rounds hold the animal: no later first round of the
    programme lists her (herd-vaccines-01-cadence verification round 1).
    Either her latest first-round listing is on a round nobody skipped
    (_first_round_listing), or a person's 'Not eligible' or 'No dose owed'
    about her dose of it still stands (standing_decision_clause), on whichever
    list it was recorded. A first round a person skipped puts off only what it
    still asked her, never such a decision. The one rule the cohort
    (first_round_clause) and the gap report (_on_first_round) read."""
    return or_(
        _first_round_listing(first_round, exclude_task_id=exclude_task_id),
        standing_decision_clause(first_round.programme),
    )


def first_round_clause(first_round: FirstRound, *, task_id: int | None) -> ColumnElement[bool]:
    """herd-vaccines-01-cadence: who a farm's first PPR or Goat Pox round
    leaves out of its programme's whole-herd cohort (register Q17,
    CAL-GOAT-POX): a goat the first rounds hold (first_round_hold_clause:
    her latest first-round listing is on a round nobody skipped, or a
    person's decision about her dose still stands), and a goat another open
    round still asks for the vaccine (owed_by_another_round_clause: a kids'
    or booster round of this month, an owed-dose list). The one deferral rule
    then judges every member at the snapshot, as on every herd list.
    ``task_id``: the round itself (its own targets never count), or None
    before it exists."""
    return and_(
        ~first_round_hold_clause(first_round, exclude_task_id=task_id),
        ~owed_by_another_round_clause(
            first_round.programme, exclude_task_id=task_id, young_stock_only=False, since=None
        ),
    )


@dataclass(frozen=True)
class RoundCohort:
    """Who a herd-level round declares as its targets, and how it credits them.

    Built from the duty's own server-owned identity (round_cohort_for_task),
    so the cadence's pre-creation probe, the creation snapshot and a later
    POST /rounds/{id}/start all apply one rule.

    ``course_programmes`` lists a whole-herd round's programmes when every
    one of them is a course programme, and is empty when the round has a
    programme outside the course (that programme is asked of every animal
    the age gate admits, so no one is left out for the course's sake).
    """

    farm_id: int
    components: tuple[str, ...]
    young_stock: YoungStockRound | None
    min_age_months: int | None
    course_programmes: tuple[CourseProgramme, ...]
    # A quarantine catch-up round (hfu-02): it asks only its batch's animals.
    catch_up: QuarantineCatchUp | None = None
    # A void catch-up round (hfu-09): it asks only the animals it lists.
    void_catch_up: VoidCatchUp | None = None
    # hfu-04: a whole-herd round's components outside the course while the
    # round is gated by age (HS in a declared ET + HS round; health-07: deworming in
    # the deworming round, gated by its own age). The kids it leaves out for
    # their age get the course programmes from the kids' rounds, and these
    # not before the round's next cycle (or, for a round with no course
    # programme, once they are old enough for it).
    young_stock_gap: tuple[str, ...] = ()
    # health-08-worm-checks: the pens a worm check lists (WORM_CHECK_PENS:
    # the pre-kidding check's five, the kid-pen count's two), as they stand on
    # the day the rule is applied; empty for every other round (every pen).
    buckets: tuple[str, ...] = ()
    # herd-round-deferrals-and-spacing: an owed-dose round asks only the
    # animals its session listed, while they are round-eligible.
    owed_session: OwedSession | None = None
    # herd-vaccines-01-cadence: a farm's first PPR or Goat Pox round asks the
    # whole-herd cohort of its programme less the goats the first rounds hold
    # (first_round_hold_clause) and the goats another open round still asks
    # for the vaccine (first_round_clause).
    first_round: FirstRound | None = None

    def in_pens_clause(self) -> ColumnElement[bool] | None:
        """The animal stands in one of the round's pens, or None for a round
        of every pen."""
        return Animal.current_bucket.in_(list(self.buckets)) if self.buckets else None

    def member_clause(self, snapshot_day: date, *, task_id: int | None) -> ColumnElement[bool]:
        base = self._base_member_clause(snapshot_day, task_id=task_id)
        if self.first_round is None:
            return base
        return and_(base, first_round_clause(self.first_round, task_id=task_id))

    def _base_member_clause(
        self, snapshot_day: date, *, task_id: int | None
    ) -> ColumnElement[bool]:
        if self.owed_session is not None:
            # The listed animals, while round-eligible (never one in
            # purchase-batch quarantine: R27).
            return and_(
                round_eligibility_clause(self.farm_id),
                Animal.id.in_(list(self.owed_session.animal_ids)),
            )
        if self.void_catch_up is not None:
            # The ACTIVE animals the void listed, batch-quarantine animals
            # included, with no age gate: the void listed only animals that
            # owe every component it asks them (hfu-09).
            return and_(
                Animal.farm_id == self.farm_id,
                Animal.status == AnimalStatus.ACTIVE.value,
                Animal.id.in_(list(self.void_catch_up.animal_ids)),
            )
        conditions: list[ColumnElement[bool]] = [round_eligibility_clause(self.farm_id)]
        in_pens = self.in_pens_clause()
        if in_pens is not None:
            conditions.append(in_pens)
        if self.catch_up is not None:
            # The batch's ACTIVE animals outside QUARANTINE (the eligibility
            # rule above), past the source rounds' age gate, that some source
            # round did not list: an animal a source round listed (added by
            # hand during quarantine, or history-corrected out of it before
            # that snapshot) had its dose, or its exclusion, there.
            conditions.append(Animal.purchase_batch_id == self.catch_up.batch_id)
            if self.min_age_months:
                conditions.append(~below_first_dose_age(self.min_age_months, snapshot_day))
            conditions.append(
                or_(
                    *(
                        ~exists().where(
                            HealthRoundTarget.task_id == source_task_id,
                            HealthRoundTarget.animal_id == Animal.id,
                        )
                        for source_task_id in self.catch_up.source_task_ids
                    )
                )
            )
            return and_(*conditions)
        if self.young_stock is not None:
            step = self.young_stock.step
            # Join unless every dose this round would ask for is already
            # asked by another open round (of any kind and age) and next
            # month's round of this step could still take the animal, were
            # that other round skipped or the animal excluded from it.
            conditions.append(
                step_member_clause(
                    step,
                    self.young_stock.anchor,
                    snapshot_day,
                    still_needed=lambda programme: (
                        ~and_(
                            owed_by_another_round_clause(
                                programme.name,
                                exclude_task_id=task_id,
                                young_stock_only=False,
                                since=None,
                            ),
                            next_month_round_takes(step, programme, snapshot_day),
                        )
                    ),
                )
            )
            return and_(*conditions)
        if self.min_age_months:
            conditions.append(~below_first_dose_age(self.min_age_months, snapshot_day))
        if self.course_programmes:
            # Join unless the course takes care of every programme of the
            # round, and only while next month's young-stock round could
            # still take the animal: its first dose falls in next month's
            # cohort window (this month's round, declared after the
            # whole-herd rounds, or an open one asks it first), or this or
            # last month's open booster round asks for its booster and next
            # month's booster round would too. An animal in the last month
            # of its catch-up stays on the herd's pen list, so a skipped
            # kids' round never leaves it with no round asking. Nor does an
            # older open kids' round still asking for the first dose (an
            # overdue duty): the kids' rounds of this and next month defer
            # to it, so the herd round lists the animal too (hfu-08: with
            # the 240-day catch-up a kid stays inside next month's window
            # for months after its own round).
            since = owing_round_horizon(snapshot_day)
            conditions.append(
                or_(
                    *(
                        ~or_(
                            and_(
                                next_month_round_takes(
                                    step_asking(self.course_programmes, programme, "first_dose"),
                                    programme,
                                    snapshot_day,
                                ),
                                ~owed_by_another_round_clause(
                                    programme.name,
                                    exclude_task_id=task_id,
                                    young_stock_only=True,
                                    since=None,
                                    before=since,
                                ),
                            ),
                            and_(
                                owed_by_another_round_clause(
                                    programme.name,
                                    exclude_task_id=task_id,
                                    young_stock_only=True,
                                    since=since,
                                ),
                                next_month_round_takes(
                                    step_asking(self.course_programmes, programme, "booster"),
                                    programme,
                                    snapshot_day,
                                ),
                            ),
                        )
                        for programme in self.course_programmes
                    )
                )
            )
        return and_(*conditions)

    def left_to_course_clause(
        self, snapshot_day: date, *, task_id: int | None
    ) -> ColumnElement[bool] | None:
        """An eligible animal this whole-herd round leaves to the young-stock course.

        Kids below the round's first-dose age and animals the course takes
        care of for every programme of the round, as the round's own rule
        decides them on ``snapshot_day``. ``None`` when the rule never leaves
        anyone out: a young-stock round, or a whole-herd round with neither
        an age gate nor a course programme. The round panel reports their
        number so nobody doses them from a shared pen (health-03); for a
        round gated only by a programme outside the course (deworming,
        health-07) they are simply too young for it. A worm check of some
        pens only (health-08-worm-checks) counts the kids too young for it in
        those pens, never the goats of the pens it does not check.
        """
        if (
            self.young_stock is not None
            or self.catch_up is not None
            or self.void_catch_up is not None
            or self.owed_session is not None
            or not self.components
        ):
            return None
        if not (self.min_age_months or self.course_programmes):
            return None
        conditions: list[ColumnElement[bool]] = [round_eligibility_clause(self.farm_id)]
        in_pens = self.in_pens_clause()
        if in_pens is not None:
            conditions.append(in_pens)
        # A first round's own restrictions (first_round_clause: goats the
        # first rounds hold, or another open round asks) leave nobody to the
        # course: only the whole-herd rule's do.
        conditions.append(~self._base_member_clause(snapshot_day, task_id=task_id))
        return and_(*conditions)


def _whole_id(value: object) -> int | None:
    """A positive int4 id from JSON args, never a bool or a string."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 1 <= value <= 2**31 - 1 else None


def quarantine_catch_up_of(title_args: object) -> tuple[QuarantineCatchUp, int | None] | None:
    """The batch, source rounds and age gate a catch-up round's args declare.

    ``None`` when they are malformed: no positive batch id, no source round
    ids (or a duplicate), or an age gate that is not a whole number of months.
    """
    if not isinstance(title_args, dict):
        return None
    batch_id = _whole_id(title_args.get("batch_id"))
    raw_sources = title_args.get("source_task_ids")
    if batch_id is None or not isinstance(raw_sources, list) or not raw_sources:
        return None
    sources = [_whole_id(item) for item in raw_sources]
    source_ids = [item for item in sources if item is not None]
    if len(source_ids) != len(raw_sources) or len(set(source_ids)) != len(source_ids):
        return None
    raw_age = title_args.get("min_age_months")
    min_age = _whole_id(raw_age)
    if raw_age is not None and min_age is None:
        return None
    return QuarantineCatchUp(batch_id, tuple(sorted(source_ids))), min_age


async def round_cohort_for_task(db: AsyncSession, task: Task) -> RoundCohort:
    """The cohort rule of a herd-level VACCINE/DEWORMING duty.

    A young-stock round's cohort is its course step's (services/young_stock).
    Every other herd round targets the eligible herd minus the young stock
    the course is responsible for: animals younger than the largest
    first-dose age among its course programmes and, when every programme is
    a course programme, animals the course takes care of for each of them.
    A young-stock duty whose args no longer name a course step gets no
    components, so it can never be snapshotted by a guessed rule. A
    quarantine catch-up round (hfu-02) asks its batch's animals, past the
    age gate its args carry, that a source round did not list; malformed
    args likewise give it no components.
    """
    components = programme_components_for_task(task)
    if not components:
        return RoundCohort(task.farm_id, (), None, None, ())
    if is_quarantine_catch_up_round(task):
        parsed = quarantine_catch_up_of(task.title_args)
        if parsed is None or len(set(components)) != len(components):
            return RoundCohort(task.farm_id, (), None, None, ())
        catch_up, min_age = parsed
        return RoundCohort(task.farm_id, components, None, min_age, (), catch_up)
    if is_void_catch_up_round(task):
        listed = void_catch_up_of(task.title_args)
        if listed is None:
            return RoundCohort(task.farm_id, (), None, None, ())
        return RoundCohort(task.farm_id, components, None, None, (), void_catch_up=listed)
    if is_owed_session_round(task):
        session = owed_session_of(task.title_args)
        if session is None:
            return RoundCohort(task.farm_id, (), None, None, ())
        return RoundCohort(task.farm_id, components, None, None, (), owed_session=session)
    # The course programmes this cohort reads doses of, with the farm's early
    # courses loaded (young_stock.with_early_courses, hfu-08 verification
    # round 1): the course counts a dose below the valid window exactly when
    # the animal's schedule page does.
    course = await with_early_courses(db, task.farm_id, await load_course(db), names=components)
    # dated-repeats-and-young-stock-guards: the booster and repeat cohort
    # (a young-stock booster round's, and the course's next-month mirror a
    # whole-herd FMD or ET round reads) asks each animal's dated repeat, read
    # from the farm's loaded inputs (young_stock.with_dated_repeats).
    if any(programme.has_dated_repeats for programme in course if programme.name in components):
        course = await with_dated_repeats(db, task.farm_id, course, names=components)
    if is_young_stock_round(task):
        young_stock = young_stock_round_of(course, task.title_key, task.title_args)
        if young_stock is None:
            return RoundCohort(task.farm_id, (), None, None, ())
        return RoundCohort(task.farm_id, components, young_stock, None, ())
    by_name = {programme.name: programme for programme in course}
    in_course = tuple(by_name[name] for name in components if name in by_name)
    # health-07 (register Q5, Q8): every programme gates by its first-dose
    # age, a course programme's and one outside the course alike (HS 4
    # months, deworming 2): no round lists a kid younger than a dose it asks.
    outside = sorted({name for name in components if name not in by_name})
    outside_ages = (
        [
            int(age)
            for age in (
                await db.execute(
                    select(VaccineTemplate.first_dose_age_months).where(
                        VaccineTemplate.name.in_(outside),
                        VaccineTemplate.first_dose_age_months.is_not(None),
                    )
                )
            ).scalars()
            if age is not None
        ]
        if outside
        else []
    )
    min_age = max(
        [programme.first_dose_age_months for programme in in_course] + outside_ages,
        default=None,
    )
    course_programmes = in_course if len(in_course) == len(components) else ()
    gap = tuple(name for name in components if name not in by_name) if min_age else ()
    # health-08-worm-checks: the pre-kidding check and the kid-pen count list
    # their pens only (register CAL-DEWORMING, LITTER-CHECKS).
    buckets = (
        WORM_CHECK_PENS.get(task.title_key or "", ())
        if task.category == TaskCategory.DEWORMING.value
        else ()
    )
    # herd-vaccines-01-cadence: a farm's first PPR or Goat Pox round is its
    # programme's whole-herd cohort (the gate and the course leave as for the
    # 15 December round) less RoundCohort.first_round_clause. Its component
    # is its key's own (programme_components_for_task fails closed on any
    # other).
    programme = herd_programme_round_programme(task)
    first_round = (
        FirstRound(programme, task.title_key)
        if programme is not None
        and task.title_key is not None
        and FIRST_ROUND_KEYS.get(programme) == task.title_key
        else None
    )
    return RoundCohort(
        task.farm_id,
        components,
        None,
        min_age or None,
        course_programmes,
        young_stock_gap=gap,
        buckets=buckets,
        first_round=first_round,
    )


async def round_cohort_has_members(
    db: AsyncSession, cohort: RoundCohort, snapshot_day: date
) -> bool:
    """Bounded existence probe: would this round snapshot anyone today?"""
    if not cohort.components:
        return False
    probe = (
        await db.execute(
            select(Animal.id).where(cohort.member_clause(snapshot_day, task_id=None)).limit(1)
        )
    ).scalar_one_or_none()
    return probe is not None


async def round_cohort_has_uncredited_member(
    db: AsyncSession, cohort: RoundCohort, snapshot_day: date
) -> bool:
    """Bounded existence probe (herd-vaccines-01-cadence): would this round
    snapshot a member whose dose of some component the snapshot's own credit
    does not cover (precredit_recent_coverage: the reach rule,
    _recent_dose_conditions, live records only)? Such a member may then be
    dosed or deferred. A farm's first PPR or Goat Pox round is issued only
    then, so a herd whose goats are all covered gets no round closed at once
    at every session.

    One LIMIT-1 statement over the cohort. A round of FMD or ET (whose credit
    reads the dated-repeats seam, _herd_seam) or of a programme no round
    credits is answered by round_cohort_has_members: the snapshot itself
    then decides, closing a round every member of which is covered."""
    if not cohort.components:
        return False
    if cohort.young_stock is not None or set(cohort.components) & _ASKED_ON_DATE_PROGRAMMES:
        return await round_cohort_has_members(db, cohort, snapshot_day)
    programmes = await herd_credit_programmes(db, cohort.components)
    if len(programmes) != len(set(cohort.components)):
        return await round_cohort_has_members(db, cohort, snapshot_day)
    uncovered: list[ColumnElement[bool]] = []
    for programme in programmes:
        conditions = _recent_dose_conditions(
            programme, TaskCategory.VACCINE.value, cohort.farm_id, snapshot_day
        )
        if conditions is None:
            # No rule credits this programme: every member is asked it.
            return await round_cohort_has_members(db, cohort, snapshot_day)
        uncovered.append(
            ~exists().where(HealthEvent.animal_id == Animal.id, live_health_event(), *conditions)
        )
    probe = (
        await db.execute(
            select(Animal.id)
            .where(cohort.member_clause(snapshot_day, task_id=None), or_(*uncovered))
            .limit(1)
        )
    ).scalar_one_or_none()
    return probe is not None


async def precredit_round_coverage(
    db: AsyncSession,
    cohort: RoundCohort,
    round_: HealthRound,
    category: str,
    snapshot_day: date,
    *,
    credited_at: datetime,
    animal_ids: Sequence[int] | None = None,
) -> None:
    """Pre-credit by the round's own rule: the course's for a young-stock
    round, a void catch-up's own (precredit_void_catch_up_coverage, hfu-09),
    the recent-dose window (precredit_recent_coverage) otherwise."""
    if cohort.void_catch_up is not None:
        await precredit_void_catch_up_coverage(
            db,
            cohort.void_catch_up,
            round_,
            category,
            snapshot_day,
            credited_at=credited_at,
            animal_ids=animal_ids,
        )
        return
    if cohort.owed_session is not None:
        await precredit_owed_session_coverage(
            db, round_, category, snapshot_day, credited_at=credited_at, animal_ids=animal_ids
        )
        return
    if cohort.young_stock is not None:
        await precredit_course_coverage(
            db,
            round_,
            cohort.young_stock.step,
            snapshot_day,
            category=category,
            credited_at=credited_at,
            animal_ids=animal_ids,
            anchor=cohort.young_stock.anchor,
        )
        return
    await precredit_recent_coverage(
        db, round_, category, snapshot_day, credited_at=credited_at, animal_ids=animal_ids
    )


async def precredit_recent_coverage(
    db: AsyncSession,
    round_: HealthRound,
    category: str,
    snapshot_day: date,
    *,
    credited_at: datetime,
    animal_ids: Sequence[int] | None = None,
) -> None:
    """Credit each target's latest dose of each required component if it qualifies.

    A qualifying dose is the animal's own HealthEvent of the round's clinical
    type, linked to the component's schedule template (or, for ET and
    Tetanus, to the pre-kidding ET + TT course: health.dose_template_names),
    that the template's credit rule admits (hfu-08, register Q1; see
    PRECREDIT_REACH_TOLERANCE_DAYS): a quarantine protocol dose, a
    department-camp dose or an earlier off-round dose. The coverage row
    points at that real event, so the evidence stays auditable.

    The reach rule ('reach': FMD, ET, PPR, Goat Pox, HS, CCPP, Anthrax). Only
    the animal's latest dose on or before ``snapshot_day`` can qualify, read
    with the doses less than 14 days before it as one dose dated on their
    first (services/vaccine_course), as the per-animal schedule reads it. It
    qualifies only while its repeat date (that first dose plus the
    template's repeat_months) reaches the programme's next whole-herd round
    after ``snapshot_day`` (herd_series) less PRECREDIT_REACH_TOLERANCE_DAYS
    (28): the dose then still covers the animal until that round would dose
    it, so the next ask is that round, never a full cycle later. So FMD and
    ET rounds credit only doses from about the 28 days before them, and PPR
    and Goat Pox rounds (a 36-month repeat, one round a year) adult doses
    from about the last two years and 28 days.

    A programme with a booster interval (FMD, ET, HS as seeded) is primed by
    two doses at least 14 days apart, the second on the booster date (the
    first dose plus ``_booster_interval(booster_weeks)``, as the schedule
    shows it). A lone first dose (a single quarantine, camp or herd dose, or
    two doses less than 14 days apart) also qualifies only while its booster
    date is still after ``snapshot_day``: the animal owes nothing before that
    date, so a round dose now would be a premature second dose. A vet-set
    next-due date on it (the schema requires a next-due authority with every
    next-due date) replaces the computed booster date, as on the schedule.
    From the booster date on, the lone dose is not credited and the round's
    dose is the booster.

    A dated repeat (a vet-set or farm-protocol next-due date on the latest
    dose of a completed course, or of a programme with no booster) is the
    dose's due date, as on the schedule (register Q1). No duty asks it on
    that date yet, so it qualifies only while the date also reaches the next
    whole-herd round less PRECREDIT_REACH_TOLERANCE_DAYS, and is more than
    the tolerance after ``snapshot_day`` (dated_repeat_floor): a vet date
    between the two is asked now, a dose given early rather than a dose no
    round asks until the next whole-herd round. A dose from the tolerance
    before ``snapshot_day`` whose own repeat date reaches keeps its credit
    while its date is more than the tolerance after ``snapshot_day``
    (dated_repeat_credited; hfu-08 verification round 1). Nearer than the
    tolerance the round gives the vet-ordered dose.

    The round's own dose (hfu-08 verification round 2): a latest dose dated
    on ``snapshot_day`` itself qualifies whatever its due date. The day the
    rule judges is the dose's own day whenever the dose was given since the
    round took the animal in (credit_open_rounds, the void's re-credit), and
    on the day the round is declared a dose given that morning is the dose
    the round gives: asking again would only give a second dose within days,
    which counts for nothing, and the vet's short booster or repeat date
    stays as it was (it has no duty yet: the known gap).

    A PPR or Goat Pox dose (juvenile revaccination) given before 6 months of
    age (the animal's known or estimated birth date; none counts it as an
    adult's dose) qualifies only while the animal is under 7 months: its
    first round from that age gives the second dose. Until then the juvenile
    rule alone decides it: a vet-set date on it (the 7-month second dose)
    keeps it credited while the date is after ``snapshot_day``, never by the
    dated-repeat floor (verification round 2).

    'none' (Deworming: worm checks, health-08-worm-checks) credits no
    earlier dose: only one dated on ``snapshot_day``, the day the rule
    judges, which for a dose given while the round is open is that dose's own
    day (credit_open_rounds), so a drench recorded through another open worm
    check, or on the goat alone, closes this check's ask too. No rule credits
    nothing.

    Set based: one INSERT ... SELECT per component over the round's targets,
    never hydrating the herd's clinical history. Targets already covered
    for the component are left alone; ``animal_ids`` limits the credit to
    newly added members (an explicit addition is credited like a snapshot).
    """
    programmes = await herd_credit_programmes(db, round_.required_components)
    member_filter = [HealthEvent.animal_id.in_(list(animal_ids))] if animal_ids is not None else []
    targets: list[int] | None = None
    for programme in programmes:
        seam: _HerdSeam | None = None
        if programme.name in _ASKED_ON_DATE_PROGRAMMES:
            if targets is None:
                query = select(HealthRoundTarget.animal_id).where(
                    HealthRoundTarget.task_id == round_.task_id
                )
                if animal_ids is not None:
                    query = query.where(HealthRoundTarget.animal_id.in_(sorted(set(animal_ids))))
                targets = [int(animal_id) for animal_id in (await db.execute(query)).scalars()]
            seam = await _herd_seam(db, round_.farm_id, programme, targets, snapshot_day)
        conditions = _recent_dose_conditions(
            programme, category, round_.farm_id, snapshot_day, seam=seam
        )
        if conditions is None:
            continue
        latest_dose = (
            select(
                literal(round_.task_id),
                HealthEvent.animal_id,
                literal(programme.name),
                literal(round_.farm_id),
                HealthEvent.id,
                literal(credited_at),
            )
            .join(
                HealthRoundTarget,
                and_(
                    HealthRoundTarget.task_id == round_.task_id,
                    HealthRoundTarget.animal_id == HealthEvent.animal_id,
                ),
            )
            .where(
                *conditions,
                live_health_event(),
                *member_filter,
                ~exists().where(
                    HealthRoundCoverage.task_id == round_.task_id,
                    HealthRoundCoverage.animal_id == HealthEvent.animal_id,
                    HealthRoundCoverage.component == programme.name,
                ),
                ~exists().where(
                    HealthRoundExclusion.task_id == round_.task_id,
                    HealthRoundExclusion.animal_id == HealthEvent.animal_id,
                ),
            )
            .distinct(HealthEvent.animal_id)
            .order_by(HealthEvent.animal_id, HealthEvent.date.desc(), HealthEvent.id.desc())
        )
        await db.execute(
            insert(HealthRoundCoverage).from_select(
                ["task_id", "animal_id", "component", "farm_id", "health_event_id", "recorded_at"],
                latest_dose,
                include_defaults=False,
            )
        )


@dataclass(frozen=True)
class HerdCreditProgramme:
    """What a whole-herd round's credit reads of one programme (hfu-08).

    ``dose_template_ids``: the templates whose linked records are its doses
    (its own, and for ET and Tetanus the pre-kidding ET + TT course too:
    health.dose_template_names).
    """

    name: str
    template_id: int
    repeat_months: float | None
    booster_weeks: float | None
    precredit_rule: str | None
    juvenile_revaccination: bool
    dose_template_ids: tuple[int, ...]


async def herd_credit_programmes(
    db: AsyncSession, names: Sequence[str]
) -> list[HerdCreditProgramme]:
    """The seeded programmes ``names`` names, as the herd credit reads them."""
    wanted = sorted(set(names))
    if not wanted:
        return []
    dose_names = sorted({part for name in wanted for part in dose_template_names(name)})
    templates = {
        template.name: template
        for template in (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name.in_(dose_names)))
        ).scalars()
    }
    return [
        HerdCreditProgramme(
            name=template.name,
            template_id=template.id,
            repeat_months=template.repeat_months,
            booster_weeks=template.booster_weeks,
            precredit_rule=template.precredit_rule,
            juvenile_revaccination=template.juvenile_revaccination,
            dose_template_ids=tuple(
                sorted(
                    templates[part].id
                    for part in dose_template_names(template.name)
                    if part in templates
                )
            ),
        )
        for name in wanted
        if (template := templates.get(name)) is not None
    ]


def _dose_of_template(
    event: type[HealthEvent], programme: HerdCreditProgramme, counted_as_dose: Sequence[int]
) -> ColumnElement[bool]:
    """``event`` is a live record a round's rule reads as a dose of the
    programme: one linked to its dose templates (its own, or the pre-kidding
    ET + TT for ET and Tetanus, hfu-08), or one of ``counted_as_dose``,
    records the caller counts as its dose whatever their linkage (hfu-09: a
    void judges a live same-day twin of a voided record, typed another way,
    by the round's own rule, and re-checks a credit that cites such a twin
    the same way). Linkage only otherwise: a later record typed under
    another template is missed, so the credit's latest-dose and vet-date
    probes can rest on an older linked dose (see the note above
    PRECREDIT_REACH_TOLERANCE_DAYS)."""
    linked = event.schedule_template_id.in_(programme.dose_template_ids)
    return and_(
        or_(linked, event.id.in_(sorted(set(counted_as_dose)))) if counted_as_dose else linked,
        live_health_event(event),
        # quarantine-v2 (R9 (3)): a seller's uncarded vaccine is history only.
        counted_dose_clause(event),
    )


def _days_after(
    day: ColumnElement[date] | InstrumentedAttribute[date], days: int
) -> ColumnElement[date]:
    """``day`` plus ``days`` (negative: before), as a date."""
    return cast(day + func.make_interval(0, 0, 0, days), Date)


def _months_after_day(
    day: ColumnElement[date] | InstrumentedAttribute[date], months: int
) -> ColumnElement[date]:
    """``day`` plus whole ``months``, month-end clamped like add_months."""
    return cast(day + func.make_interval(0, months), Date)


@dataclass(frozen=True)
class _HerdSeam:
    """What the herd credit's seam reads for FMD and ET (dated-repeats-and-
    young-stock-guards): the stamped ET protocol dates, as the one rule
    derives them as of the round's day ({animal: (group's first dose, date)};
    used only for the same group), and the Bakrid festivals whose FMD hold
    a Qurbani lot male's FMD date keeps the reach floor in."""

    stamped_protocol: Mapping[int, tuple[date, date]]
    fmd_festivals: tuple[date, ...]


async def _herd_seam(
    db: AsyncSession,
    farm_id: int,
    programme: HerdCreditProgramme,
    animal_ids: Sequence[int],
    snapshot_day: date,
) -> _HerdSeam:
    """The seam's inputs for a herd round's credit of ``programme`` as of
    ``snapshot_day`` over ``animal_ids`` (a fixed number of statements)."""
    stamped: dict[int, tuple[date, date]] = {}
    if programme.name == ET_TEMPLATE and animal_ids:
        inputs = await load_dated_repeat_inputs(db, farm_id, animal_ids=animal_ids)
        for animal_id, repeat in inputs.repeats(ET_TEMPLATE, snapshot_day).items():
            if repeat.kind == "protocol" and repeat.stamped:
                stamped[animal_id] = (repeat.group_first, repeat.due)
    festivals: tuple[date, ...] = ()
    if programme.name == "FMD":
        threshold = reach_threshold(programme.name, snapshot_day, programme.repeat_months)
        if threshold is not None:
            festivals = tuple(
                fmd_hold_festivals(
                    snapshot_day + timedelta(days=PRECREDIT_REACH_TOLERANCE_DAYS + 1), threshold
                )
            )
    return _HerdSeam(MappingProxyType(stamped), festivals)


def _qurbani_lot_member(
    festival: date,
    animal_id: ColumnElement[int] | ColumnElement[int | None] | InstrumentedAttribute[int | None],
    farm_id: ColumnElement[int] | InstrumentedAttribute[int],
) -> ColumnElement[bool]:
    """The animal ``animal_id`` of farm ``farm_id`` (the caller's correlated
    columns) is in Bakrid ``festival``'s lot (bakrid_guard.qurbani_cohort)."""
    return (
        select(Animal.id)
        .where(Animal.id == animal_id, Animal.farm_id == farm_id, qurbani_cohort(festival))
        .exists()
    )


def _recent_dose_conditions(
    programme: HerdCreditProgramme,
    category: str,
    farm_id: int,
    snapshot_day: date,
    *,
    counted_as_dose: Sequence[int] = (),
    seam: _HerdSeam | None = None,
) -> list[ColumnElement[bool]] | None:
    """The outer ``HealthEvent`` credits a herd round as of ``snapshot_day``.

    precredit_recent_coverage's whole dose rule (see its docstring), by the
    programme's precredit_rule: the reach rule (hfu-08), the round's own dose
    alone for 'none' (Deworming, health-08-worm-checks: a dose dated on
    ``snapshot_day``, the day the rule judges), or ``None`` for a programme a
    round never credits (no rule, or neither a series nor a repeat interval).
    One definition for the credit and for its read-only twin
    (credited_dose_ids); its pure twin is herd_window_credit. hfu-09: a
    voided record is no dose and never hides or primes one, so every alias
    reads live records only. ``counted_as_dose`` (credited_dose_ids only)
    adds records the rule reads as doses of the template whatever their
    linkage (_dose_of_template). ``seam`` (FMD and ET, _herd_seam): the
    dated-repeats-and-young-stock-guards seam, as herd_window_credit applies
    it; without it a vet's FMD or ET date still counts once more than the
    tolerance after the round (no lot male's FMD hold is read), and a
    stamped protocol date keeps the plain reach.
    """
    if programme.precredit_rule == PrecreditRule.NONE.value:
        # A dose dated on the judged day is the latest on or before it (the
        # credit's DISTINCT ON keeps that day's newest record).
        return [
            HealthEvent.farm_id == farm_id,
            _dose_of_template(HealthEvent, programme, counted_as_dose),
            HealthEvent.type == category,
            live_health_event(),
            HealthEvent.date == snapshot_day,
        ]
    if programme.precredit_rule != PrecreditRule.REACH.value:
        return None
    threshold = reach_threshold(programme.name, snapshot_day, programme.repeat_months)
    if threshold is None:
        return None
    # Served by ix_health_events_animal_template_latest. The schedule
    # template's type constraint already confines these probes to
    # VACCINE / DEWORMING / TREATMENT rows, exactly the per-animal
    # schedule's linked dose set.
    later_dose = aliased(HealthEvent, name="later_dose")
    group_dose = aliased(HealthEvent, name="group_dose")
    vet_dose = aliased(HealthEvent, name="vet_dose")
    prior_dose = aliased(HealthEvent, name="prior_dose")
    # The latest dose's group: its doses less than BOOSTER_COUNT_MIN_DAYS
    # before it, one dose dated on the first (services/vaccine_course).
    group_from = _days_after(HealthEvent.date, -(BOOSTER_COUNT_MIN_DAYS - 1))
    first_day = (
        select(func.min(group_dose.date))
        .where(
            group_dose.animal_id == HealthEvent.animal_id,
            group_dose.farm_id == HealthEvent.farm_id,
            _dose_of_template(group_dose, programme, counted_as_dose),
            live_health_event(group_dose),
            group_dose.date >= group_from,
            tuple_(group_dose.date, group_dose.id) <= tuple_(HealthEvent.date, HealthEvent.id),
        )
        .correlate(HealthEvent)
        .scalar_subquery()
    )
    # A vet-set next-due date on the group's newest dose that carries one,
    # as the schedule reads it: authoritative.
    vet_date = (
        select(vet_dose.next_due_date)
        .where(
            vet_dose.animal_id == HealthEvent.animal_id,
            vet_dose.farm_id == HealthEvent.farm_id,
            _dose_of_template(vet_dose, programme, counted_as_dose),
            live_health_event(vet_dose),
            vet_dose.date >= group_from,
            tuple_(vet_dose.date, vet_dose.id) <= tuple_(HealthEvent.date, HealthEvent.id),
            vet_dose.next_due_date.is_not(None),
            # dated-repeats-and-young-stock-guards: a protocol date is never
            # the vet's (health.vet_next_due).
            vet_dose.next_due_authority.not_in(sorted(ET_PROTOCOL_AUTHORITIES)),
        )
        .order_by(vet_dose.date.desc(), vet_dose.id.desc())
        .limit(1)
        .correlate(HealthEvent)
        .scalar_subquery()
    )
    # The group's repeat date (its first dose plus repeat_months) reaches
    # the next whole-herd round less the tolerance.
    reaches: ColumnElement[bool] = (
        first_day >= earliest_reaching_dose_day(threshold, programme.repeat_months)
        if programme.repeat_months and programme.repeat_months > 0
        else false()
    )
    # A PPR or Goat Pox dose given under 6 months (register Q1; no birth
    # date: an adult's dose) counts only while the animal is under 7 months,
    # and the juvenile rule alone decides it (herd_window_credit's
    # juvenile_until): its vet date counts while it is after the round.
    juvenile_dose: ColumnElement[bool] = false()
    juvenile_counts: ColumnElement[bool] | None = None
    if programme.juvenile_revaccination:
        dob = (
            select(func.coalesce(Animal.date_of_birth, Animal.estimated_dob))
            .where(Animal.id == HealthEvent.animal_id, Animal.farm_id == HealthEvent.farm_id)
            .correlate(HealthEvent)
            .scalar_subquery()
        )
        juvenile_dose = and_(
            dob.is_not(None), first_day < _months_after_day(dob, JUVENILE_DOSE_MAX_AGE_MONTHS)
        )
        juvenile_counts = or_(
            dob.is_(None),
            first_day >= _months_after_day(dob, JUVENILE_DOSE_MAX_AGE_MONTHS),
            _months_after_day(dob, JUVENILE_CREDIT_MAX_AGE_MONTHS) > snapshot_day,
        )
    # A dated repeat, the set-based twin of dated_repeat_credited: its date
    # reaches the floor (the next whole-herd round less the tolerance, and
    # more than the tolerance after the round), or the group is from the
    # tolerance before the round, its own repeat reaches and its date is
    # more than the tolerance after the round. A juvenile dose's date counts
    # while it is after the round instead.
    tolerance = timedelta(days=PRECREDIT_REACH_TOLERANCE_DAYS)
    # The seam (dated-repeats-and-young-stock-guards, dated_repeat_credited's
    # asked_on_date): a completed FMD or ET course's vet date is asked on its
    # date by the booster and repeat round, so it counts while it is more
    # than the tolerance after the round; a Qurbani lot male's FMD date
    # inside his Bakrid's FMD hold keeps the floor.
    asked_on_date: ColumnElement[bool] = false()
    if programme.name in _ASKED_ON_DATE_PROGRAMMES:
        held = [
            and_(
                vet_date >= fmd_hold_span(festival)[0],
                vet_date <= fmd_hold_span(festival)[1],
                _qurbani_lot_member(festival, HealthEvent.animal_id, HealthEvent.farm_id),
            )
            for festival in (seam.fmd_festivals if seam is not None else ())
        ]
        asked_on_date = ~or_(*held) if held else true()
    dated_repeat = and_(
        vet_date.is_not(None),
        or_(
            and_(juvenile_dose, reaches, vet_date > snapshot_day),
            and_(
                ~juvenile_dose,
                or_(
                    and_(asked_on_date, vet_date > snapshot_day + tolerance),
                    vet_date >= dated_repeat_floor(snapshot_day, threshold),
                    and_(
                        reaches,
                        first_day >= snapshot_day - tolerance,
                        vet_date > snapshot_day + tolerance,
                    ),
                ),
            ),
        ),
    )
    # A stamped ET protocol date, as the one rule derives it (bound from
    # _herd_seam for the same group): counts while it is more than the
    # tolerance after the round; an unstamped or unmatched one keeps the
    # plain reach.
    protocol_credit: ColumnElement[bool] = false()
    protocol_matched: ColumnElement[bool] = false()
    if seam is not None and seam.stamped_protocol and programme.name == ET_TEMPLATE:
        ids = sorted(seam.stamped_protocol)
        bound = (
            func.unnest(
                literal(ids, ARRAY(Integer)),
                literal([seam.stamped_protocol[key][0] for key in ids], ARRAY(Date)),
                literal([seam.stamped_protocol[key][1] for key in ids], ARRAY(Date)),
            )
            .table_valued("animal_id", "group_first", "due")
            .render_derived(name="stamped_protocol")
        )
        protocol_matched = (
            select(bound.c.animal_id)
            .where(bound.c.animal_id == HealthEvent.animal_id, bound.c.group_first == first_day)
            .correlate(HealthEvent)
            .exists()
        )
        protocol_credit = (
            select(bound.c.animal_id)
            .where(
                bound.c.animal_id == HealthEvent.animal_id,
                bound.c.group_first == first_day,
                bound.c.due > snapshot_day + tolerance,
            )
            .correlate(HealthEvent)
            .exists()
        )
    completed_course_credit = or_(
        dated_repeat,
        and_(vet_date.is_(None), protocol_credit),
        and_(vet_date.is_(None), ~protocol_matched, reaches),
    )
    # The round's own dose: the latest dose is dated on the day the round
    # judges, whatever its due date (see PRECREDIT_REACH_TOLERANCE_DAYS).
    own_dose = HealthEvent.date == snapshot_day
    conditions: list[ColumnElement[bool]] = [
        HealthEvent.farm_id == farm_id,
        _dose_of_template(HealthEvent, programme, counted_as_dose),
        HealthEvent.type == category,
        live_health_event(),
        HealthEvent.date <= snapshot_day,
        # The schedule reads the programme's status from the latest dose's
        # group, so only the latest dose can credit the round.
        ~exists().where(
            later_dose.animal_id == HealthEvent.animal_id,
            later_dose.farm_id == HealthEvent.farm_id,
            _dose_of_template(later_dose, programme, counted_as_dose),
            live_health_event(later_dose),
            later_dose.date <= snapshot_day,
            tuple_(later_dose.date, later_dose.id) > tuple_(HealthEvent.date, HealthEvent.id),
        ),
    ]
    if programme.booster_weeks:
        # A course is boosted by a dose at least 14 days after an earlier
        # one. An unboosted course (a lone first dose, or doses less than 14
        # days apart) is credited only while its booster date (the vet's
        # date, else its first dose plus the interval) is still after
        # snapshot_day: the schedule shows it DONE with the booster ahead,
        # so the round must not ask yet. Its repeat date must reach the next
        # round as well.
        boosted = exists().where(
            prior_dose.animal_id == HealthEvent.animal_id,
            prior_dose.farm_id == HealthEvent.farm_id,
            _dose_of_template(prior_dose, programme, counted_as_dose),
            live_health_event(prior_dose),
            prior_dose.date <= _days_after(HealthEvent.date, -BOOSTER_COUNT_MIN_DAYS),
        )
        booster_not_yet_due_after = snapshot_day - _booster_interval(float(programme.booster_weeks))
        booster_ahead = or_(
            and_(vet_date.is_not(None), vet_date > snapshot_day),
            and_(vet_date.is_(None), first_day > booster_not_yet_due_after),
        )
        conditions.append(
            or_(
                own_dose,
                and_(boosted, completed_course_credit),
                and_(~boosted, booster_ahead, reaches),
            )
        )
    else:
        conditions.append(or_(own_dose, completed_course_credit))
    if juvenile_counts is not None:
        conditions.append(juvenile_counts)
    return conditions


async def credited_dose_ids(
    db: AsyncSession,
    cohort: RoundCohort,
    round_: HealthRound,
    category: str,
    component: str,
    snapshot_day: date,
    event_ids: Sequence[int],
    *,
    counted_as_dose: Sequence[int] = (),
) -> set[int]:
    """Which of ``event_ids`` the round's own pre-credit rule
    (precredit_round_coverage) admits as ``component``'s dose as of
    ``snapshot_day``: the course's rule for a young-stock round, a void
    catch-up's own (catch_up_pair_standing), the recent-dose rule otherwise.
    A read, never a credit (hfu-09: a void re-checks the credit a voided
    earlier dose may have primed).

    ``counted_as_dose``: records the course or recent-dose rule reads as
    doses of the component whatever their linkage, as the round's linked
    doses are (hfu-09: a live same-day twin of a voided record typed as
    'PPR + Goat Pox', or a credit that cites one). A void catch-up's rule
    already reads every linkage."""
    if not event_ids or component not in round_.required_components:
        return set()
    wanted = sorted(set(event_ids))
    if cohort.owed_session is not None:
        # The owed rule's read-only twin (RI10): the round's own credit rule
        # for each live dose of the component on or before the day.
        lines = [
            line
            for line in await vaccine_dose_lines(
                db, round_.farm_id, list(cohort.owed_session.animal_ids), upto=snapshot_day
            )
            if line.event_id in wanted and component in line.programmes
        ]
        anchors = await owed_anchors(
            db,
            round_.farm_id,
            animal_ids=sorted({line.animal_id for line in lines}),
            programmes=[component],
        )
        return {
            line.event_id
            for line in lines
            if await _owed_line_settles(
                db, anchors.get((line.animal_id, component)), line, cohort.owed_session.session
            )
        }
    if cohort.young_stock is not None:
        return await course_credited_dose_ids(
            db,
            round_,
            cohort.young_stock.step,
            component,
            snapshot_day,
            category=category,
            event_ids=wanted,
            counted_as_dose=counted_as_dose,
            anchor=cohort.young_stock.anchor,
        )
    template = (
        await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == component))
    ).scalar_one_or_none()
    if template is None:
        return set()
    if cohort.void_catch_up is not None:
        owners = {
            int(event_id): int(animal_id)
            for event_id, animal_id in (
                await db.execute(
                    select(HealthEvent.id, HealthEvent.animal_id).where(
                        HealthEvent.farm_id == round_.farm_id,
                        HealthEvent.id.in_(wanted),
                        HealthEvent.type == category,
                        live_health_event(),
                    )
                )
            ).all()
            if animal_id is not None
        }
        standing = await catch_up_pair_standing(
            db,
            round_.farm_id,
            template,
            sorted(set(owners.values())),
            snapshot_day,
            rule="herd" if component in cohort.void_catch_up.herd_components else "schedule",
            anchor=cohort.void_catch_up.anchor_of(component),
        )
        return {
            event_id
            for event_id, animal_id in owners.items()
            if standing.get(animal_id, (True, None)) == (False, event_id)
        }
    programme = next(iter(await herd_credit_programmes(db, [component])), None)
    if programme is None:
        return set()
    seam: _HerdSeam | None = None
    if programme.name in _ASKED_ON_DATE_PROGRAMMES:
        seam_animals = sorted(
            {
                int(animal_id)
                for animal_id in (
                    await db.execute(
                        select(HealthEvent.animal_id).where(
                            HealthEvent.farm_id == round_.farm_id,
                            HealthEvent.id.in_(wanted),
                            live_health_event(),
                        )
                    )
                ).scalars()
                if animal_id is not None
            }
        )
        seam = await _herd_seam(db, round_.farm_id, programme, seam_animals, snapshot_day)
    conditions = _recent_dose_conditions(
        programme,
        category,
        round_.farm_id,
        snapshot_day,
        counted_as_dose=counted_as_dose,
        seam=seam,
    )
    if conditions is None:
        return set()
    rows = await db.execute(
        select(HealthEvent.id).where(*conditions, live_health_event(), HealthEvent.id.in_(wanted))
    )
    return {int(event_id) for event_id in rows.scalars()}


CatchUpRule = Literal["schedule", "herd"]


async def catch_up_pair_standing(
    db: AsyncSession,
    farm_id: int,
    template: VaccineTemplate,
    animal_ids: Sequence[int],
    day: date,
    *,
    rule: CatchUpRule,
    anchor: date | None = None,
) -> dict[int, tuple[bool, int | None]]:
    """Does each animal owe ``template``'s dose on ``day``, by ``rule``? (hfu-09)

    ``{animal_id: (owed, cite)}``, from the animal's live dose evidence dated
    on or before ``day`` (load_dose_evidence, record_programme_names):

    * schedule rule: her schedule row as of ``day`` asks for the dose
      (owes_on_schedule: overdue, unknown, or due on or before ``day``);
    * herd rule (``anchor``, the day the closed herd round that lost the
      dose took her in): her schedule asks for it, or that round would not
      count any dose of hers on that day nor any she had since
      (herd_anchor_credit).

    ``cite`` is the latest dose her schedule row reads when she owes
    nothing. The void decides with this function on its business day, and
    the void catch-up credits with it (precredit_void_catch_up_coverage) with
    the same rule and anchor, so it asks exactly until a dose answers.

    dated-repeats-and-young-stock-guards: an ET row reads the animal's
    protocol group and pre-kidding records (the schedule's protocol date),
    and the herd rule reads the seam as the round's own credit does
    (herd_window_credit): the dated repeat as the one rule derives it as of
    ``anchor`` and, for FMD, the Qurbani lot's FMD hold spans. The seam reads
    no pen, so a void decides as the snapshot did.
    """
    ids = sorted(set(animal_ids))
    if not ids:
        return {}
    animals = list(
        (
            await db.execute(select(Animal).where(Animal.farm_id == farm_id, Animal.id.in_(ids)))
        ).scalars()
    )
    dobs = {animal.id: animal.effective_dob for animal in animals}
    # health-07: an ET row reads whether the dam protected the kid, as the
    # schedule page does (an early course counts only without that cover).
    dams = (
        await et_dam_protection(db, farm_id, [animal for animal in animals if animal.dam_id])
        if template.name == ET_TEMPLATE
        else {}
    )
    evidence = await load_dose_evidence(db, farm_id, ids, [template], upto=day)
    inputs: DatedRepeatInputs | None = (
        await load_dated_repeat_inputs(db, farm_id, animal_ids=ids)
        if template.name in _ASKED_ON_DATE_PROGRAMMES
        else None
    )
    spans: dict[int, list[tuple[date, date]]] = {}
    if template.name == "FMD" and rule == "herd" and anchor is not None:
        threshold = reach_threshold(template.name, anchor, template.repeat_months)
        if threshold is not None:
            for festival in fmd_hold_festivals(
                anchor + timedelta(days=PRECREDIT_REACH_TOLERANCE_DAYS + 1), threshold
            ):
                for animal_id in (
                    await db.execute(
                        select(Animal.id).where(
                            Animal.farm_id == farm_id,
                            Animal.id.in_(ids),
                            qurbani_cohort(festival),
                        )
                    )
                ).scalars():
                    spans.setdefault(int(animal_id), []).append(fmd_hold_span(festival))
    standing: dict[int, tuple[bool, int | None]] = {}
    for animal_id in ids:
        found = evidence.get(animal_id, {}).get(template.id)
        et_row = template.name == ET_TEMPLATE and inputs is not None
        row = schedule_standing(
            template,
            found,
            dobs.get(animal_id),
            day,
            dam_et_protected=dams.get(animal_id),
            et_protocol_group=inputs.group_now(animal_id) if et_row and inputs else None,
            pre_kidding_ids=inputs.pre_kidding_ids(animal_id) if et_row and inputs else frozenset(),
        )
        owed = owes_on_schedule(row, day)
        if not owed and rule == "herd":
            owed = (
                anchor is None
                or herd_anchor_credit(
                    template,
                    found,
                    anchor,
                    dob=dobs.get(animal_id),
                    dated_repeat=(
                        inputs.repeat_of(template.name, animal_id, anchor)
                        if inputs is not None and anchor is not None
                        else None
                    ),
                    fmd_hold_spans=spans.get(animal_id, ()),
                )
                is None
            )
        standing[animal_id] = (owed, None if owed else row.latest_dose_id)
    return standing


async def precredit_void_catch_up_coverage(
    db: AsyncSession,
    listed: VoidCatchUp,
    round_: HealthRound,
    category: str,
    snapshot_day: date,
    *,
    credited_at: datetime,
    animal_ids: Sequence[int] | None = None,
) -> None:
    """Credit a void catch-up round's targets that owe nothing on ``snapshot_day``.

    For each component, each target (``animal_ids`` narrows them) not
    excluded here and not yet covered for it, whose live doses leave nothing
    owed by the component's own rule and anchor (catch_up_pair_standing): the
    coverage cites the latest dose her schedule row reads, whatever its
    linkage (an unlinked "ET + TT" counts for ET and TT). At the round's own
    snapshot this credits nobody (the void listed only animals that owed);
    afterwards a right dose entered late, with its true earlier date, closes
    her ask once it counts by the same rule (hfu-09, decide equals credit).
    """
    templates = {
        template.name: template
        for template in (
            await db.execute(
                select(VaccineTemplate).where(VaccineTemplate.name.in_(round_.required_components))
            )
        ).scalars()
    }
    wanted = sorted(set(animal_ids)) if animal_ids is not None else None
    for component in round_.required_components:
        template = templates.get(component)
        if template is None:
            continue
        open_query = select(HealthRoundTarget.animal_id).where(
            HealthRoundTarget.task_id == round_.task_id,
            ~exists().where(
                HealthRoundExclusion.task_id == HealthRoundTarget.task_id,
                HealthRoundExclusion.animal_id == HealthRoundTarget.animal_id,
            ),
            ~component_settled_clause(
                component, HealthRoundTarget.task_id, HealthRoundTarget.animal_id
            ),
        )
        if wanted is not None:
            open_query = open_query.where(HealthRoundTarget.animal_id.in_(wanted))
        open_ids = list((await db.execute(open_query)).scalars())
        if not open_ids:
            continue
        standing = await catch_up_pair_standing(
            db,
            round_.farm_id,
            template,
            open_ids,
            snapshot_day,
            rule="herd" if component in listed.herd_components else "schedule",
            anchor=listed.anchor_of(component),
        )
        cited = {
            animal_id: cite
            for animal_id, (owed, cite) in standing.items()
            if not owed and cite is not None
        }
        if not cited:
            continue
        # Only a live record of the round's clinical type may cover it.
        kinds = {
            int(event_id)
            for event_id in (
                await db.execute(
                    select(HealthEvent.id).where(
                        HealthEvent.farm_id == round_.farm_id,
                        HealthEvent.id.in_(sorted(set(cited.values()))),
                        HealthEvent.type == category,
                        live_health_event(),
                    )
                )
            ).scalars()
        }
        rows = [
            {
                "task_id": round_.task_id,
                "animal_id": animal_id,
                "component": component,
                "farm_id": round_.farm_id,
                "health_event_id": event_id,
                "recorded_at": credited_at,
            }
            for animal_id, event_id in sorted(cited.items())
            if event_id in kinds
        ]
        if rows:
            await db.execute(insert(HealthRoundCoverage), rows)


async def ensure_round_snapshot(
    db: AsyncSession, task: Task, *, snapshot_day: date | None = None
) -> HealthRound:
    """Snapshot the eligible herd once, under the caller's task/creation lock.

    The eligible animals are KEY SHARE-locked in ascending id first, and the
    target insert walks them in the same order (health-13): every snapshot
    caller, not only the start route, then shares the lifecycle writers'
    canonical ANIMAL(id) lock order instead of the (bucket, tag) index order
    the FK checks would otherwise follow. Recent qualifying doses are
    pre-credited against ``snapshot_day`` (the farm's business date when the
    caller does not pass one). A cohort with no eligible animal could never
    be completed, so none is minted: the caller defers or reports it.

    The cohort is the round's own rule (round_cohort_for_task): the
    young-stock course step for a young-stock round; otherwise the eligible
    herd minus the young stock the course takes care of, measured on
    ``snapshot_day``. Either way an animal is left out only when every dose
    the round would ask it for is asked elsewhere (see the module docstring).
    """
    current = await db.get(HealthRound, task.id)
    if current is not None:
        return current
    if not is_herd_round(task) or task.status != "PENDING":
        raise ValueError("Only a pending herd health duty can start a round")
    cohort = await round_cohort_for_task(db, task)
    components = cohort.components
    if not components:
        raise ValueError("Declare a recognized vaccine/deworming programme before starting a round")
    if snapshot_day is None:
        farm = await db.get(Farm, task.farm_id)
        snapshot_day = today(farm.timezone) if farm is not None else today()
    members = cohort.member_clause(snapshot_day, task_id=task.id)
    locked_ids = (
        (
            await db.execute(
                select(Animal.id)
                .where(members)
                .order_by(Animal.id)
                .with_for_update(read=True, key_share=True, of=Animal)
            )
        )
        .scalars()
        .all()
    )
    if not locked_ids:
        raise ValueError(ROUND_HAS_NO_MEMBERS_DETAIL)
    snapshot_at = utcnow()
    current = HealthRound(
        farm_id=task.farm_id,
        task_id=task.id,
        snapshot_at=snapshot_at,
        required_components=list(components),
    )
    db.add(current)
    await db.flush()
    # Set based: a large herd does not hydrate its entire clinical history.
    await db.execute(
        insert(HealthRoundTarget).from_select(
            ["task_id", "animal_id", "farm_id", "added_at"],
            select(literal(task.id), Animal.id, Animal.farm_id, literal(snapshot_at))
            .where(members)
            .order_by(Animal.id),
            include_defaults=False,
        )
    )
    total = (
        await db.execute(
            select(func.count())
            .select_from(HealthRoundTarget)
            .where(HealthRoundTarget.task_id == task.id)
        )
    ).scalar_one()
    if total == 0:
        # The eligible set emptied between the lock and the insert; the
        # caller's transaction must roll the declaration back.
        raise ValueError(ROUND_HAS_NO_MEMBERS_DETAIL)
    await precredit_round_coverage(
        db, cohort, current, task.category, snapshot_day, credited_at=snapshot_at
    )
    # herd-round-deferrals-and-spacing (D5): the one deferral rule's rows for
    # the units the credit left, judged on the snapshot day (the farm's
    # today), with the round's due date.
    await apply_round_deferrals(db, task, current, snapshot_day, today=snapshot_day)
    return current


def recorded_components(round_: HealthRound, target: str, template_name: str | None) -> list[str]:
    """An explicit combined target covers both; a blank covers one chosen item.

    Blank is target_is_blank (health-06): a target with no recognised token
    (a dash, the vaccine's name in Telugu) names no component, so it covers
    only the chosen one. Before, any non-empty text counted as explicit and,
    naming nothing, matched (and covered) every component of the round.
    """
    if not target_is_blank(target):
        components = [
            name for name in round_.required_components if target_matches_template(target, name)
        ]
    else:
        components = [template_name] if template_name in round_.required_components else []
    if not components:
        raise ValueError("Health evidence must name a required round component")
    return components


async def require_round_targets(
    db: AsyncSession, round_: HealthRound, animal_ids: list[int], components: list[str]
) -> None:
    """Reject unsnapshotted/excluded members, already recorded components and
    doses a person's decision on another list ended (RI12)."""
    targets = set(
        (
            await db.execute(
                select(HealthRoundTarget.animal_id).where(
                    HealthRoundTarget.task_id == round_.task_id,
                    HealthRoundTarget.animal_id.in_(animal_ids),
                    ~exists().where(
                        HealthRoundExclusion.task_id == HealthRoundTarget.task_id,
                        HealthRoundExclusion.animal_id == HealthRoundTarget.animal_id,
                    ),
                )
            )
        ).scalars()
    )
    if targets != set(animal_ids):
        raise ValueError(
            "Round targets changed: add new arrivals explicitly and omit excluded members"
        )
    if (
        await db.execute(
            select(HealthRoundCoverage.animal_id)
            .where(
                HealthRoundCoverage.task_id == round_.task_id,
                HealthRoundCoverage.animal_id.in_(animal_ids),
                HealthRoundCoverage.component.in_(components),
            )
            .limit(1)
        )
    ).first() is not None:
        raise ValueError(
            "A selected round component is already recorded; review the remaining targets"
        )
    # RI12 (verification round 3): a dose a person's decision on another list
    # ended is no longer this round's to give, as an excluded member's is not
    # (a review read before the decision is stale); a dose given anyway goes
    # on her own one-goat record.
    for component in components:
        if (
            await db.execute(
                select(HealthRoundTarget.animal_id)
                .where(
                    HealthRoundTarget.task_id == round_.task_id,
                    HealthRoundTarget.animal_id.in_(animal_ids),
                    ended_by_decision_clause(
                        component, HealthRoundTarget.task_id, HealthRoundTarget.animal_id
                    ),
                )
                .limit(1)
            )
        ).first() is not None:
            raise ValueError(ROUND_DECISION_ENDED_DETAIL)


async def add_round_coverage(
    db: AsyncSession, round_: HealthRound, events: list[HealthEvent], components: list[str]
) -> None:
    for event in events:
        if event.animal_id is None:
            raise ValueError("Round coverage requires individual-animal evidence")
        for component in components:
            db.add(
                HealthRoundCoverage(
                    farm_id=round_.farm_id,
                    task_id=round_.task_id,
                    animal_id=event.animal_id,
                    component=component,
                    health_event_id=event.id,
                )
            )
    await db.flush()


async def open_round_task_ids(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], category: str
) -> list[int]:
    """Pending, snapshotted herd-level rounds of ``category`` that ask any of
    ``animal_ids`` (as a target they have not excluded), in ascending id.

    These are the rounds a dose recorded for those animals may also count
    for (credit_open_rounds). The caller already holds the animals' row
    locks, which every snapshot and target change touching those animals
    also needs, so the set cannot grow before the caller locks these tasks
    (in ascending id, together with any task the event is linked to).
    """
    if not animal_ids:
        return []
    rows = await db.execute(
        select(HealthRoundTarget.task_id)
        .join(
            Task,
            and_(Task.id == HealthRoundTarget.task_id, Task.farm_id == HealthRoundTarget.farm_id),
        )
        .where(
            HealthRoundTarget.farm_id == farm_id,
            HealthRoundTarget.animal_id.in_(list(animal_ids)),
            Task.status == TaskStatus.PENDING.value,
            Task.category == category,
            Task.animal_id.is_(None),
            Task.purchase_batch_id.is_(None),
            ~exists().where(
                HealthRoundExclusion.task_id == HealthRoundTarget.task_id,
                HealthRoundExclusion.animal_id == HealthRoundTarget.animal_id,
            ),
        )
        .distinct()
        .order_by(HealthRoundTarget.task_id)
    )
    return list(rows.scalars())


async def credit_open_rounds(
    db: AsyncSession,
    tasks: Sequence[Task],
    animal_ids: Sequence[int],
    dose_day: date,
    *,
    credited_at: datetime,
) -> list[Task]:
    """Credit newly recorded doses to the other open rounds that ask for them.

    However a dose is recorded — through another round (an ET booster round
    and the May ET round both listing a kid), per animal at a department
    camp, or as a batch's protocol dose — each open herd-level round in
    ``tasks`` that lists the animal re-applies its own pre-credit rule
    (precredit_round_coverage) to ``animal_ids``: the course's rule for a
    young-stock round, the recent-dose rule otherwise, exactly as at its
    snapshot. The rule is applied as of the later of the dose's date
    (``dose_day``) and the round's due date: a dose given since the round
    was declared is the dose it asks for (the herd rule counts a latest dose
    dated on the day it judges as the round's own dose, whatever booster or
    repeat date the vet wrote on it: hfu-08 verification round 2), while one
    dated before it (entered late) counts only as the snapshot would have
    counted it, so a dose from last season never closes this season's round.
    The coverage points at the real event, so the round stops asking for a
    dose the animal has had, and an animal one round left out because
    another round asks it really is covered once that dose is given. Returns
    the rounds that are now complete; the caller closes them, attributed to
    nobody (the evidence closed them, as a fully pre-credited round is closed
    at its snapshot).

    The caller holds the rows of every task in ``tasks`` locked.
    """
    completed: list[Task] = []
    for task in tasks:
        if task.status != TaskStatus.PENDING.value or not is_herd_round(task):
            continue
        round_ = await db.get(HealthRound, task.id)
        if round_ is None:
            continue
        cohort = await round_cohort_for_task(db, task)
        if not cohort.components:
            # A malformed young-stock round has no rule to credit by.
            continue
        await precredit_round_coverage(
            db,
            cohort,
            round_,
            task.category,
            max(dose_day, task.due_date),
            credited_at=credited_at,
            animal_ids=animal_ids,
        )
        if await round_is_complete(db, round_):
            completed.append(task)
    return completed


def _settled_units(round_: HealthRound) -> Any:
    """The round's settled (animal, component) units of non-excluded targets:
    covered, deferred by the one deferral rule, or ended by a person's
    decision on another list (ended_by_decision_clause, RI12), each counted
    once (herd-round-deferrals-and-spacing, I5). ``covered`` and ``deferred``
    say which; a unit a decision ended is neither."""
    not_excluded_coverage = ~exists().where(
        HealthRoundExclusion.task_id == HealthRoundCoverage.task_id,
        HealthRoundExclusion.animal_id == HealthRoundCoverage.animal_id,
    )
    not_excluded_deferral = ~exists().where(
        HealthRoundExclusion.task_id == VaccineDeferral.task_id,
        HealthRoundExclusion.animal_id == VaccineDeferral.animal_id,
    )
    decided = [
        select(
            HealthRoundTarget.animal_id.label("animal_id"),
            literal(component, Text).label("component"),
            literal(0, Integer).label("covered"),
            literal(0, Integer).label("deferred"),
        ).where(
            HealthRoundTarget.task_id == round_.task_id,
            ~exists().where(
                HealthRoundExclusion.task_id == HealthRoundTarget.task_id,
                HealthRoundExclusion.animal_id == HealthRoundTarget.animal_id,
            ),
            ended_by_decision_clause(
                component, HealthRoundTarget.task_id, HealthRoundTarget.animal_id
            ),
        )
        for component in round_.required_components
    ]
    return union_all(
        select(
            HealthRoundCoverage.animal_id.label("animal_id"),
            HealthRoundCoverage.component.label("component"),
            literal(1, Integer).label("covered"),
            literal(0, Integer).label("deferred"),
        ).where(
            HealthRoundCoverage.task_id == round_.task_id,
            HealthRoundCoverage.component.in_(round_.required_components),
            not_excluded_coverage,
        ),
        select(
            VaccineDeferral.animal_id.label("animal_id"),
            cast(VaccineDeferral.programme, Text).label("component"),
            literal(0, Integer).label("covered"),
            literal(1, Integer).label("deferred"),
        ).where(
            VaccineDeferral.task_id == round_.task_id,
            VaccineDeferral.programme.in_(round_.required_components),
            not_excluded_deferral,
        ),
        *decided,
    ).subquery("settled_units")


async def round_counts(db: AsyncSession, round_: HealthRound) -> tuple[int, int, int, int]:
    """Return total members, exclusions, covered members and remaining units.

    A unit (animal, component) is settled when it is covered, deferred
    (herd-round-deferrals-and-spacing: a vaccine_deferrals row) or ended by a
    person's decision on another list (RI12), counted once when it is more
    than one; ``covered`` counts the members covered for every component,
    ``remaining`` the units still asked."""
    total = (
        await db.execute(
            select(func.count())
            .select_from(HealthRoundTarget)
            .where(HealthRoundTarget.task_id == round_.task_id)
        )
    ).scalar_one()
    excluded = (
        await db.execute(
            select(func.count())
            .select_from(HealthRoundExclusion)
            .where(HealthRoundExclusion.task_id == round_.task_id)
        )
    ).scalar_one()
    settled = _settled_units(round_)
    per_unit = (
        select(
            settled.c.animal_id,
            settled.c.component,
            func.max(settled.c.covered).label("covered"),
        )
        .group_by(settled.c.animal_id, settled.c.component)
        .subquery("per_unit")
    )
    per_animal = (
        select(
            per_unit.c.animal_id,
            func.count().label("units"),
            func.sum(per_unit.c.covered).label("covered_units"),
        )
        .group_by(per_unit.c.animal_id)
        .subquery("per_animal")
    )
    covered, units = (
        await db.execute(
            select(
                func.count().filter(per_animal.c.covered_units == len(round_.required_components)),
                func.coalesce(func.sum(per_animal.c.units), 0),
            )
        )
    ).one()
    remaining = (total - excluded) * len(round_.required_components) - int(units)
    return total, excluded, covered, remaining


async def round_deferral_counts(db: AsyncSession, round_: HealthRound) -> tuple[int, int]:
    """(deferred targets, deferred units) of a round: its non-excluded
    targets' units deferred by the one deferral rule and not covered
    (herd-round-deferrals-and-spacing); a unit only a decision on another
    list ended (RI12) is settled but not deferred."""
    settled = _settled_units(round_)
    per_unit = (
        select(
            settled.c.animal_id,
            settled.c.component,
            func.max(settled.c.covered).label("covered"),
            func.max(settled.c.deferred).label("deferred"),
        )
        .group_by(settled.c.animal_id, settled.c.component)
        .subquery("deferred_per_unit")
    )
    targets, units = (
        await db.execute(
            select(
                func.count(func.distinct(per_unit.c.animal_id)),
                func.count(),
            ).where(per_unit.c.covered == 0, per_unit.c.deferred == 1)
        )
    ).one()
    return int(targets), int(units)


async def round_is_complete(db: AsyncSession, round_: HealthRound) -> bool:
    total, _excluded, _covered, remaining = await round_counts(db, round_)
    # An empty farm is no evidence of a completed treatment round.
    return total > 0 and remaining == 0


async def settled_components(db: AsyncSession, task_id: int, animal_id: int) -> set[str]:
    """The components list ``task_id`` has settled for ``animal_id``:
    covered, deferred by the one deferral rule, or ended by a person's
    decision on another list (component_settled_clause's twin for one
    target)."""
    covered = set(
        (
            await db.execute(
                select(HealthRoundCoverage.component).where(
                    HealthRoundCoverage.task_id == task_id,
                    HealthRoundCoverage.animal_id == animal_id,
                )
            )
        ).scalars()
    )
    deferred = set(
        (
            await db.execute(
                select(VaccineDeferral.programme).where(
                    VaccineDeferral.task_id == task_id,
                    VaccineDeferral.animal_id == animal_id,
                )
            )
        ).scalars()
    )
    round_ = await db.get(HealthRound, task_id)
    decided = (
        {component for _animal, component in await decided_units(db, round_, [animal_id])}
        if round_ is not None
        else set()
    )
    return covered | deferred | decided


@dataclass(frozen=True)
class EndedElsewhere:
    """One of a round's asks that a person's decision on another list ended
    (RI12): the component, the list it was recorded on (identified like a
    duty on the board) and the decision's kind, reason and time."""

    animal_id: int
    component: str
    task_id: int
    title_key: str | None
    title_args: dict[str, Any]
    title: str
    exclusion_kind: str
    reason: str
    recorded_at: datetime


async def ended_elsewhere(
    db: AsyncSession, round_: HealthRound, animal_ids: Sequence[int]
) -> dict[int, list[EndedElsewhere]]:
    """{animal: [EndedElsewhere, ...]} for the non-excluded targets of
    ``round_`` among ``animal_ids``: per component, in the round's order, the
    latest decision on another list that ended its ask here
    (ended_by_decision_clause's own conditions). The caller leaves out the
    units it shows as covered."""
    ids = sorted(set(animal_ids))
    found: dict[int, list[EndedElsewhere]] = {}
    if not ids:
        return found
    for component in round_.required_components:
        asked = aliased(HealthRoundTarget)
        decision = aliased(HealthRoundExclusion)
        decided_round = aliased(HealthRound)
        decided_task = aliased(Task)
        rows = (
            await db.execute(
                select(
                    asked.animal_id,
                    decision.task_id,
                    decision.exclusion_kind,
                    decision.reason,
                    decision.recorded_at,
                    decided_task.title_key,
                    decided_task.title_args,
                    decided_task.title,
                )
                .where(
                    asked.task_id == round_.task_id,
                    asked.animal_id.in_(ids),
                    ~exists().where(
                        HealthRoundExclusion.task_id == asked.task_id,
                        HealthRoundExclusion.animal_id == asked.animal_id,
                    ),
                    *_decision_conditions(component, asked, decision, decided_round, decided_task),
                )
                .order_by(asked.animal_id, decision.recorded_at.desc(), decision.task_id.desc())
            )
        ).all()
        seen: set[int] = set()
        for animal_id, task_id, kind, reason, recorded_at, title_key, title_args, title in rows:
            if int(animal_id) in seen:
                continue
            seen.add(int(animal_id))
            found.setdefault(int(animal_id), []).append(
                EndedElsewhere(
                    animal_id=int(animal_id),
                    component=component,
                    task_id=int(task_id),
                    title_key=title_key,
                    title_args=dict(title_args or {}),
                    title=title,
                    exclusion_kind=kind,
                    reason=reason,
                    recorded_at=recorded_at,
                )
            )
    return found


async def decided_units(
    db: AsyncSession, round_: HealthRound, animal_ids: Sequence[int]
) -> set[tuple[int, str]]:
    """The (animal, component) units of ``round_`` among ``animal_ids`` that
    a person's 'Not eligible' or 'No dose owed' on another list ended
    (ended_by_decision_clause, RI12), in one statement."""
    ids = sorted(set(animal_ids))
    if not ids:
        return set()
    selects = [
        select(
            HealthRoundTarget.animal_id.label("animal_id"),
            literal(component, Text).label("component"),
        ).where(
            HealthRoundTarget.task_id == round_.task_id,
            HealthRoundTarget.animal_id.in_(ids),
            ended_by_decision_clause(
                component, HealthRoundTarget.task_id, HealthRoundTarget.animal_id
            ),
        )
        for component in round_.required_components
    ]
    if not selects:
        return set()
    statement = selects[0] if len(selects) == 1 else union_all(*selects)
    return {
        (int(animal_id), str(component))
        for animal_id, component in (await db.execute(statement)).all()
    }


async def _rounds_asking_animal(db: AsyncSession, farm_id: int, animal_id: int) -> list[int]:
    """Open herd-level vaccination and deworming rounds that list
    ``animal_id`` without an exclusion, in ascending id."""
    return sorted(
        {
            *await open_round_task_ids(db, farm_id, [animal_id], TaskCategory.VACCINE.value),
            *await open_round_task_ids(db, farm_id, [animal_id], TaskCategory.DEWORMING.value),
        }
    )


async def departure_may_close_recurring_round(
    db: AsyncSession, farm_id: int, animal_id: int
) -> bool:
    """Could ``animal_id`` leaving the herd close a recurring herd round?

    A lock-free read the status change makes before its animal lock (hfu-07).
    Closing a recurring round (a manager's own herd duty with ``recur_days``,
    started as a round) spawns its next occurrence, and every transition that
    adds a duty takes the per-farm manual-duty queue mutex first (FARM ->
    ANIMAL -> TASK), so the status change takes it when this answers yes.
    Every path that lists an animal in a round takes that mutex as well (a
    round start, an explicit addition, a release, the cadence sweep). A round
    that lists the animal only after this read, started between it and the
    animal lock, is still left and closed without the mutex, as a dose
    recorded through another round closes one (credit_open_rounds): the
    successor insert is idempotent per series and due date.
    """
    round_ids = await _rounds_asking_animal(db, farm_id, animal_id)
    if not round_ids:
        return False
    recurring = await db.execute(
        select(Task.id)
        .where(Task.farm_id == farm_id, Task.id.in_(round_ids), Task.recur_days.is_not(None))
        .limit(1)
    )
    return recurring.first() is not None


async def leave_open_rounds(
    db: AsyncSession,
    farm_id: int,
    animal_id: int,
    *,
    status: str,
    departure_day: date,
    user: User,
) -> list[Task]:
    """Take a departed animal off every open herd round that still asks it (hfu-07).

    Called by the status change (death, sale or cull) once the animal's own
    duties are skipped, with the animal's row locked. Each PENDING herd-level
    vaccination or deworming round that lists the animal without an exclusion
    gets one, with the reason ``LEFT_THE_HERD_REASON`` (the status in lower
    case and the farm-local departure date), attributed to ``user``. A round
    whose every required component the animal already has keeps it as a
    dosed member: nothing is owed, and the dose stays on the round's record.

    Lock order: the caller holds the animal's row, which every snapshot,
    target change and dose for this animal also takes, so the set of rounds
    cannot grow, and the animal's coverage cannot change, before the rounds'
    TASK rows are locked here in ascending id. This waits for a held round
    task instead of skipping it: every holder (a dose recorded for other
    animals, a cohort change, a release, a round start) took its own animal
    locks first and never needs this animal's, so there is no cycle, and a
    skipped round would keep the departed animal for good. A round closed
    while this waited is left alone. Returns the rounds with nothing left to
    record; the caller completes them attributed to ``user``, as the
    exclusion route does.
    """
    round_ids = await _rounds_asking_animal(db, farm_id, animal_id)
    if not round_ids:
        return []
    tasks = list(
        (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == farm_id,
                    Task.id.in_(round_ids),
                    Task.status == TaskStatus.PENDING.value,
                )
                .order_by(Task.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )
    reason = LEFT_THE_HERD_REASON.format(status=status.lower(), date=departure_day.isoformat())
    left: list[tuple[Task, HealthRound]] = []
    for task in tasks:
        round_ = await db.get(HealthRound, task.id)
        if round_ is None:  # pragma: no cover - a round target exists only with its round
            continue
        if (await settled_components(db, task.id, animal_id)).issuperset(
            round_.required_components
        ):
            # Covered or deferred on every component (herd-round-deferrals-
            # and-spacing): nothing is asked, so no exclusion.
            continue
        db.add(
            HealthRoundExclusion(
                farm_id=farm_id,
                task_id=task.id,
                animal_id=animal_id,
                reason=reason,
                recorded_by_id=user.id,
                exclusion_kind=ExclusionKind.LEFT_THE_HERD.value,
            )
        )
        left.append((task, round_))
    if not left:
        return []
    await db.flush()
    return [task for task, round_ in left if await round_is_complete(db, round_)]


async def add_released_animals_to_open_rounds(
    db: AsyncSession,
    farm_id: int,
    batch_id: int,
    released_ids: Sequence[int],
    release_day: date,
    user: User | None,
) -> list[Task]:
    """Give a released purchase batch back to the herd's rounds (hfu-02).

    Called by the batch's quarantine release once its moves are flushed,
    with the animals it released and the farm day the release reached the
    server (duties-02: its moves may carry an earlier day, when the crew did
    the work, never a later one).

    * **Open rounds.** Every PENDING whole-herd round with a declared cohort
      (not a young-stock course round) lists each released animal its own
      rule admits on ``release_day`` and does not list yet, with the reason
      ``RELEASED_FROM_QUARANTINE_REASON`` attributed to ``user``, and credits
      it exactly as an explicit addition (precredit_round_coverage): the
      protocol's PPR or deworming dose covers that programme, a lone FMD,
      ET+TT or Goat Pox dose only while its booster date is ahead, and CCPP
      or HS stay asked.
    * **Rounds that ran while the batch was on the farm (hfu-13).** A DONE
      or VERIFIED whole-herd round declared (farm-local snapshot date) on or
      before ``release_day`` that ran while the batch was on the farm
      (declared on or after its arrival, or open on its arrival day and
      closed, farm time, on or after it) and does not list every released
      animal gave the herd a dose the batch never had. One herd-level
      catch-up round per release asks the components the protocol never
      gives (CCPP, HS) of the batch's animals outside quarantine that such a
      round did not list, gated like its source round. An open whole-herd
      round that also lists them (just listed above, or listed before: last
      year's declared HS round still PENDING) leaves the component owed all the
      same (health-fu-01): that round may be skipped as an overdue duty, and
      a skip asks nothing again. Both duties then ask, each names the other
      on the animal's row (other_rounds_asking), and a dose recorded in
      either counts in the other (credit_open_rounds). It is due on
      ``release_day`` and pre-credited; nothing is issued when nothing is
      owed or nobody passes the gate, and never twice for a batch. Before
      hfu-13 only a round declared after the arrival counted: a batch
      bought while the herd's CCPP round (then issued every 1 January) was
      still open got its CCPP only if the herd was still being dosed at
      release.

    quarantine-v2 round A, repair 1 (amendment A1, INV3): no goat is
    vaccinated on the day she leaves QUARANTINE (RELEASED_TODAY, OD-18 3.3).
    That reason is judged live only and never stored as a round's row
    (vaccine_deferrals.LIVE_ONLY_REASONS), so the rounds she joins and the
    catch-up round leave her out on the release day and ask her from the
    next day.

    Lock order: the caller holds the batch's ANIMAL rows and the release
    TASK (and the per-farm manual-duty queue mutex, taken first by the
    route); the open round TASKs are locked here in ascending id. Returns
    the rounds the evidence now completes; the caller closes them,
    attributed to nobody, as a fully pre-credited round is closed.
    """
    released = sorted(set(released_ids))
    if not released:
        return []
    completed: list[Task] = []
    candidate_ids = list(
        (
            await db.execute(
                select(Task.id)
                .join(
                    HealthRound,
                    and_(HealthRound.task_id == Task.id, HealthRound.farm_id == Task.farm_id),
                )
                .where(
                    Task.farm_id == farm_id,
                    Task.status == TaskStatus.PENDING.value,
                    _whole_herd_round_clause(),
                )
                .order_by(Task.id)
            )
        ).scalars()
    )
    if candidate_ids:
        # A round closed by a concurrent dose while this waited for its lock
        # is skipped here (the recheck of the status) and judged as a closed
        # round below, which reads it after the wait.
        open_rounds = list(
            (
                await db.execute(
                    select(Task)
                    .where(
                        Task.farm_id == farm_id,
                        Task.id.in_(candidate_ids),
                        Task.status == TaskStatus.PENDING.value,
                    )
                    .order_by(Task.id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalars()
        )
        added_by_id = user.id if user is not None else None
        # The ledger pairs an addition's reason with its author.
        reason = (
            RELEASED_FROM_QUARANTINE_REASON.format(batch_id=batch_id)
            if added_by_id is not None
            else None
        )
        for task in open_rounds:
            if not joins_released_batches(task):
                continue
            round_ = await db.get(HealthRound, task.id)
            if round_ is None:
                continue
            cohort = await round_cohort_for_task(db, task)
            if not cohort.components:
                continue
            added_at = utcnow()
            added = list(
                (
                    await db.execute(
                        insert(HealthRoundTarget)
                        .from_select(
                            [
                                "task_id",
                                "animal_id",
                                "farm_id",
                                "added_at",
                                "added_by_id",
                                "inclusion_reason",
                            ],
                            select(
                                literal(task.id),
                                Animal.id,
                                Animal.farm_id,
                                literal(added_at),
                                literal(added_by_id, Integer),
                                literal(reason, Text),
                            )
                            .where(
                                Animal.farm_id == farm_id,
                                Animal.id.in_(released),
                                cohort.member_clause(release_day, task_id=task.id),
                                ~exists().where(
                                    HealthRoundTarget.task_id == task.id,
                                    HealthRoundTarget.animal_id == Animal.id,
                                ),
                            )
                            .order_by(Animal.id),
                            include_defaults=False,
                        )
                        .returning(HealthRoundTarget.animal_id)
                    )
                ).scalars()
            )
            if not added:
                continue
            await precredit_round_coverage(
                db,
                cohort,
                round_,
                task.category,
                release_day,
                credited_at=added_at,
                animal_ids=added,
            )
            # herd-round-deferrals-and-spacing: the added animals' rows, dated
            # the release day.
            await apply_round_deferrals(
                db, task, round_, release_day, today=release_day, animal_ids=added
            )
            if await round_is_complete(db, round_):
                completed.append(task)
    catch_up = await _issue_quarantine_catch_up_round(db, farm_id, batch_id, released, release_day)
    if catch_up is not None:
        catch_up_round = await db.get(HealthRound, catch_up.id)
        if catch_up_round is not None and await round_is_complete(db, catch_up_round):
            completed.append(catch_up)
    return completed


async def _issue_quarantine_catch_up_round(
    db: AsyncSession,
    farm_id: int,
    batch_id: int,
    released: Sequence[int],
    release_day: date,
) -> Task | None:
    """The catch-up round of add_released_animals_to_open_rounds, if owed.

    A source is a DONE or VERIFIED whole-herd round that ran while the batch
    was on the farm (hfu-13): its farm-local snapshot date is on or before
    ``release_day``, and it was declared on or after the batch's arrival or
    closed (``completed_at``, farm time) on or after it. A round still open
    on the arrival day would have taken the batch had it stayed open until
    the release, so how fast the herd was dosed must not decide whether the
    batch gets the dose. A round declared and closed before the arrival
    gave the herd its dose before the batch came: the batch waits for the
    next cycle, like any later purchase. A SKIPPED round is never a source.
    It is due on the release day and asks its goats from the next day (the
    live RELEASED_TODAY reason keeps them off it that day and is never
    stored: quarantine-v2 round A, repair 1, amendment A1).
    """
    already = (
        await db.execute(
            select(Task.id)
            .where(
                Task.farm_id == farm_id,
                Task.title_key == QUARANTINE_CATCH_UP_ROUND_KEY,
                Task.animal_id.is_(None),
                Task.purchase_batch_id.is_(None),
                Task.title_args["batch_id"].as_string() == str(batch_id),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if already is not None:
        return None
    bought = (
        await db.execute(
            select(PurchaseBatch).where(
                PurchaseBatch.id == batch_id, PurchaseBatch.farm_id == farm_id
            )
        )
    ).scalar_one_or_none()
    farm = await db.get(Farm, farm_id)
    arrival = bought.date if bought is not None else None
    if bought is None or arrival is None or farm is None or arrival > release_day:
        return None
    protocol_gives = quarantine_protocol_programmes(bought)
    # A one-day margin around the farm-local window in UTC; the exact
    # farm-local snapshot and close dates are checked below.
    since_arrival = datetime.combine(arrival - timedelta(days=1), time.min)
    rows = (
        await db.execute(
            select(Task, HealthRound)
            .join(
                HealthRound,
                and_(HealthRound.task_id == Task.id, HealthRound.farm_id == Task.farm_id),
            )
            .where(
                Task.farm_id == farm_id,
                Task.status.in_((TaskStatus.DONE.value, TaskStatus.VERIFIED.value)),
                _whole_herd_round_clause(),
                HealthRound.snapshot_at
                < datetime.combine(release_day + timedelta(days=2), time.min),
                or_(HealthRound.snapshot_at >= since_arrival, Task.completed_at >= since_arrival),
            )
            .order_by(Task.id)
        )
    ).all()

    timezone_name = farm.timezone

    def ran_while_on_farm(task: Task, round_: HealthRound) -> bool:
        declared = business_date(round_.snapshot_at, timezone_name)
        if declared > release_day:
            return False
        if declared >= arrival:
            return True
        # Declared before the arrival: a source only if still open on the
        # arrival day. A DONE/VERIFIED duty always has completed_at
        # (ck_tasks_completion_timestamp).
        return (
            task.completed_at is not None
            and business_date(task.completed_at, timezone_name) >= arrival
        )

    sources = [(task, round_) for task, round_ in rows if ran_while_on_farm(task, round_)]
    if not sources:
        return None
    released_set = set(released)
    listed: dict[int, set[int]] = {}
    for task_id, animal_id in (
        await db.execute(
            select(HealthRoundTarget.task_id, HealthRoundTarget.animal_id).where(
                HealthRoundTarget.task_id.in_([task.id for task, _round in sources]),
                HealthRoundTarget.animal_id.in_(list(released)),
            )
        )
    ).all():
        listed.setdefault(task_id, set()).add(animal_id)
    owed: set[str] = set()
    source_ids: list[int] = []
    gates: list[int | None] = []
    for task, round_ in sources:
        missing = [name for name in round_.required_components if name not in protocol_gives]
        if not missing or listed.get(task.id, set()) >= released_set:
            continue
        owed.update(missing)
        source_ids.append(task.id)
        gates.append((await round_cohort_for_task(db, task)).min_age_months)
    if not owed:
        return None
    # One round per release, with one age gate. Since health-07 every
    # programme gates by its own first-dose age (register Q5): sources gated
    # differently (a quarantine long enough to span a CCPP round, gated at 3
    # months, and an HS round, at HS's 4, both declared by the farm) take the oldest gate, as one
    # whole-herd round of those programmes would, so no animal is asked a
    # dose it is too young for (before health-07, the most inclusive gate).
    known_gates = [gate for gate in gates if gate is not None]
    min_age = max(known_gates) if known_gates else None
    components = sorted(owed)
    title_args: dict[str, object] = {
        "batch_id": batch_id,
        "components": components,
        "min_age_months": min_age,
        "source_task_ids": sorted(source_ids),
        "due_date": release_day.isoformat(),
    }
    title = _CATCH_UP_TITLE.format(batch_id=batch_id, components=", ".join(components))
    # The cohort rule reads only the duty's server-owned identity, so an
    # unsaved row describes it exactly (the probe cadence also makes).
    planned = Task(
        farm_id=farm_id,
        title=title,
        due_date=release_day,
        category=TaskCategory.VACCINE.value,
        title_key=QUARANTINE_CATCH_UP_ROUND_KEY,
        title_args=dict(title_args),
    )
    if not await round_cohort_has_members(
        db, await round_cohort_for_task(db, planned), release_day
    ):
        return None
    task = await _add_task(
        db,
        farm_id,
        title,
        release_day,
        TaskCategory.VACCINE,
        title_key=QUARANTINE_CATCH_UP_ROUND_KEY,
        title_args=title_args,
    )
    await db.flush()
    await ensure_round_snapshot(db, task, snapshot_day=release_day)
    return task


# ---------------------------------------------------------------------------
# H08-GAP: the drench-vaccine spacing warning (health-08-worm-checks)
# ---------------------------------------------------------------------------
GapKind = Literal["DRENCH", "VACCINE"]


@dataclass(frozen=True)
class DrenchVaccineGap:
    """A goat's record of the other half of a drench-vaccine pair, less than
    DEWORM_VACCINE_WARN_DAYS from the reviewed dose's day, before or after it
    (the nearest such record). ``kind`` is what that record was: a drench or
    a vaccine dose; ``name`` its product as recorded (a drench) or the gap
    programme it gave (a vaccine)."""

    animal_id: int
    date: date
    kind: GapKind
    name: str | None


def drench_record_clause() -> ColumnElement[bool]:
    """SQL twin of what counts as a drench for the spacing
    (medicine_reference.gives_drench): every live DEWORMING record, and a live
    record whose stored substances give a macrocyclic lactone (an ivermectin
    injection for mange, a doramectin pour-on; a registered brand counts by
    its ticked ingredient). The column is filled at write time
    (medicine-register), so a vaccine or exam whose text names ivermectin
    never counts. hfu-09: a voided record gave nothing. Its callers still
    pass live_health_event() themselves beside it (quarantine-v2 round A,
    repair 1), so the hfu-09 census sees every reader's live filter."""
    return and_(
        live_health_event(),
        or_(
            HealthEvent.type == HealthEventType.DEWORMING.value,
            HealthEvent.substances.has_any(
                postgresql_array(list(MACROCYCLIC_LACTONES), type_=String)
            ),
        ),
    )


def gap_programmes_of(names: Sequence[str]) -> tuple[str, ...]:
    """The DEWORM_GAP_PROGRAMMES among ``names``, in that order."""
    return tuple(name for name in DEWORM_GAP_PROGRAMMES if name in names)


async def vaccine_record_gap_programmes(
    db: AsyncSession,
    *,
    linked: str | None,
    schedule_template_name: str | None,
    product_name: str | None,
    disease_target: str | None,
) -> tuple[str, ...]:
    """The gap programmes a VACCINE record so described gives, read as every
    dose reader reads a record (health.record_programme_names): its linked
    programme and what its product or target names."""
    templates = list((await db.execute(select(VaccineTemplate))).scalars())
    return gap_programmes_of(
        record_programme_names(
            linked=linked,
            event_type=HealthEventType.VACCINE.value,
            schedule_template_name=schedule_template_name,
            product_name=product_name,
            disease_target=disease_target,
            programmes=templates,
            # A record under review (a warning): the farm's own dose.
            seller_unverified=False,
        )
    )


async def drench_vaccine_gaps(
    db: AsyncSession,
    farm_id: int,
    animal_ids: Sequence[int],
    on: date,
    *,
    gives: GapKind,
) -> dict[int, DrenchVaccineGap]:
    """Each of these animals' nearest record of the other half of the pair,
    less than DEWORM_VACCINE_WARN_DAYS from ``on`` in either order (H08-GAP).

    ``gives`` is what the reviewed record gives on ``on``: a "VACCINE" of a
    DEWORM_GAP_PROGRAMMES programme (the other half is a drench:
    drench_record_clause), or a "DRENCH" (the other half is a VACCINE record
    whose programmes, read by record_programmes, include a gap programme; ET,
    TT and the pre-kidding ET + TT are not among them). Both sides of ``on``:
    a dose recorded after the reviewed day (a review dated back) is as close.
    Live records only (hfu-09: a voided record gave nothing). A soft warning
    for the review and the one-animal record; nothing is ever refused for it.
    """
    ids = sorted(set(animal_ids))
    if not ids:
        return {}
    reach = timedelta(days=DEWORM_VACCINE_WARN_DAYS - 1)
    window = [
        HealthEvent.farm_id == farm_id,
        HealthEvent.animal_id.in_(ids),
        HealthEvent.date >= on - reach,
        HealthEvent.date <= on + reach,
    ]
    candidates: list[DrenchVaccineGap] = []
    if gives == "VACCINE":
        for animal_id, day, product in (
            await db.execute(
                select(HealthEvent.animal_id, HealthEvent.date, HealthEvent.product_name)
                .where(*window, live_health_event(), drench_record_clause())
                .order_by(HealthEvent.animal_id, HealthEvent.date, HealthEvent.id)
            )
        ).all():
            if animal_id is not None:
                candidates.append(DrenchVaccineGap(int(animal_id), day, "DRENCH", product))
    else:
        templates = list((await db.execute(select(VaccineTemplate))).scalars())
        for event in (
            await db.execute(
                select(HealthEvent)
                .where(
                    *window,
                    live_health_event(),
                    HealthEvent.type == HealthEventType.VACCINE.value,
                )
                .order_by(HealthEvent.animal_id, HealthEvent.date, HealthEvent.id)
            )
        ).scalars():
            given = gap_programmes_of(record_programmes(event, templates))
            if given and event.animal_id is not None:
                candidates.append(
                    DrenchVaccineGap(event.animal_id, event.date, "VACCINE", given[0])
                )
    nearest: dict[int, DrenchVaccineGap] = {}
    for gap in candidates:
        current = nearest.get(gap.animal_id)
        # The nearest day; on a tie the earlier one (the record given first).
        if current is None or (abs((gap.date - on).days), gap.date) < (
            abs((current.date - on).days),
            current.date,
        ):
            nearest[gap.animal_id] = gap
    return nearest


# ---------------------------------------------------------------------------
# herd-round-deferrals-and-spacing: the one deferral rule on every list
# ---------------------------------------------------------------------------
# The rule itself is pure (services/vaccine_deferrals.deferral_for over
# DEFERRAL_RULES). This section reads its facts (load_deferral_facts), writes
# the author-less vaccine_deferrals rows that settle a round's unit
# (apply_round_deferrals, refresh_round_deferrals, apply_batch_deferrals),
# defines the owed doses those rows and the OTHER exclusions leave
# (owed_doses) and the owed-dose rounds that ask them
# (list_owed_session_candidates), and keeps the crew's 'Not fit today' marks
# (add_fitness_marks) with the vet's review at a second failure.
_FMD = vaccine_deferrals.FMD
_PPR = vaccine_deferrals.PPR
_GOAT_POX = vaccine_deferrals.GOAT_POX
_CLOSTRIDIAL: frozenset[str] = frozenset(vaccine_deferrals.FMD_CLOSTRIDIAL_PROGRAMMES)
_FMD_ONLY: frozenset[str] = frozenset({_FMD})
# Repair 1 (R38, R39): the live course vaccines the second-dose season and the
# live-dose warning read (PPR and Goat Pox).
_LIVE_COURSE: frozenset[str] = frozenset({_PPR, _GOAT_POX})
_LOOKBACK_FOR_MARKS = timedelta(days=vaccine_deferrals.FITNESS_RECHECK_MIN_DAYS - 1)
_SPACING_BACK = timedelta(days=vaccine_deferrals.FMD_CLOSTRIDIAL_SPACING_DAYS - 1)
_LISTED_REACH = timedelta(days=vaccine_deferrals.FMD_CLOSTRIDIAL_SPACING_DAYS - 1)
# The breeding outcomes a recorded service may have (UNASSESSED: the doe
# left the herd unassessed, never judged here).
_SERVICE_OUTCOMES: tuple[str, ...] = (
    BreedingOutcome.PENDING.value,
    BreedingOutcome.CONFIRMED_PREGNANT.value,
    BreedingOutcome.FAILED.value,
    BreedingOutcome.ABORTED.value,
)
# Owed doses: the reason an OTHER exclusion stands for, and the clostridial
# vial an animal owing both is given in one handling (health-06).
EXCLUDED_REASON = "EXCLUDED"
_ET_TT_GROUP: tuple[str, ...] = (ET_TEMPLATE, TETANUS_TEMPLATE)


def list_kind_for_task(task: Task | None) -> ListKind:
    """The kind of vaccine list ``task`` is (services/vaccine_deferrals
    ListKind): RECORD with no task; DUTY for a goat's own duty; BATCH for a
    purchase batch's protocol duty; KIDS and BOOSTER for the young-stock
    rounds; OWED for an owed-dose round; HERD for every other herd round
    (calendar, PPR, owner-declared, quarantine and void catch-ups)."""
    if task is None:
        return ListKind.RECORD
    if task.animal_id is not None:
        return ListKind.DUTY
    if task.purchase_batch_id is not None:
        return ListKind.BATCH
    if task.title_key in (YOUNG_STOCK_FIRST_DOSE_ROUND_KEY, YOUNG_STOCK_SECOND_DOSE_ROUND_KEY):
        return ListKind.KIDS
    if task.title_key == YOUNG_STOCK_BOOSTER_ROUND_KEY:
        return ListKind.BOOSTER
    if task.title_key == OWED_DOSE_SESSION_ROUND_KEY:
        return ListKind.OWED
    return ListKind.HERD


@dataclass(frozen=True)
class VaccineDoseLine:
    """One live VACCINE record of a goat, as every dose reader reads it
    (health.record_programme_names): its record date, its dose day
    (coalesce(dosed_on, date)) and the programmes it gave."""

    event_id: int
    animal_id: int
    record_date: date
    dose_day: date
    programmes: frozenset[str]
    created_at: datetime
    # quarantine-v2 (R9): a seller's dose (given_before_purchase; a carded
    # one counts for courses and reach, never for a protocol duty or floor;
    # an uncarded one gives no programmes at all), and the purchase batch a
    # batch-scope record was written for.
    seller: bool = False
    purchase_batch_id: int | None = None


@dataclass(frozen=True)
class RecordSpacing:
    """Which spacing warnings a VACCINE record opens (dated-repeats-and-young-
    stock-guards repair 1; register CAL-FMD (3) both ways, owner research
    items R38, R40), from its programmes as the evidence rule reads them:
    a clostridial one (FMD_CLOSTRIDIAL_PROGRAMMES: ET, ET + TT pre-kidding,
    Tetanus, Black Quarter) warns of an FMD dose near it; FMD warns of a
    clostridial dose just after it; PPR or Goat Pox warns of another live
    dose under four weeks from it."""

    gives_clostridial: bool = False
    gives_fmd: bool = False
    gives_live: bool = False

    @property
    def warns(self) -> bool:
        return self.gives_clostridial or self.gives_fmd or self.gives_live


def record_spacing_of(names: Collection[str | None]) -> RecordSpacing:
    """The spacing warnings a record giving ``names`` opens (a round's parts,
    a batch duty's programmes, a record's programmes); an unnamed vaccine
    (None) opens none: the one deferral rule judges it."""
    named = {name for name in names if name is not None}
    return RecordSpacing(
        gives_clostridial=bool(named & _CLOSTRIDIAL),
        gives_fmd=_FMD in named,
        gives_live=bool(named & _LIVE_COURSE),
    )


async def vaccine_record_spacing(
    db: AsyncSession,
    *,
    linked: str | None,
    schedule_template_name: str | None,
    product_name: str | None,
    disease_target: str | None,
) -> RecordSpacing:
    """The spacing warnings a VACCINE record so described opens, read as every
    dose reader reads a record (health.record_programme_names over the
    farm's VaccineTemplate rows, as vaccine_record_gap_programmes does)."""
    templates = list((await db.execute(select(VaccineTemplate))).scalars())
    return record_spacing_of(
        record_programme_names(
            linked=linked,
            event_type=HealthEventType.VACCINE.value,
            schedule_template_name=schedule_template_name,
            product_name=product_name,
            disease_target=disease_target,
            programmes=templates,
            # A record under review (a warning): the farm's own dose.
            seller_unverified=False,
        )
    )


@dataclass(frozen=True)
class SpacingDoses:
    """The spacing warnings' doses per animal (spacing_doses_near): the
    nearest FMD dose day, and the nearest (dose day, programme) of a
    clostridial dose after an FMD record and of another live dose."""

    fmd_doses_near: Mapping[int, date]
    clostridial_doses_after: Mapping[int, tuple[date, str]]
    live_doses_near: Mapping[int, tuple[date, str]]


def _named(programmes: frozenset[str], wanted: Sequence[str]) -> str | None:
    """The first of ``wanted`` a dose line gave."""
    return next((name for name in wanted if name in programmes), None)


async def spacing_doses_near(
    db: AsyncSession,
    farm_id: int,
    animal_ids: Sequence[int],
    on: date,
    *,
    gives: RecordSpacing,
) -> SpacingDoses:
    """Each animal's doses the spacing warnings name for a record whose dose
    day is ``on`` (repair 1), each family computed on its own:

    * ``fmd_doses_near`` (a clostridial record, R33, R40): the nearest live
      FMD dose less than FMD_CLOSTRIDIAL_SPACING_DAYS (7) days from ``on``,
      either side;
    * ``clostridial_doses_after`` (an FMD record, R40): the nearest live ET,
      ET + TT, tetanus or Black Quarter dose 1 to 6 days after ``on``, with
      its programme (one before it is the deferral rule's refusal);
    * ``live_doses_near`` (a PPR or goat pox record, R35, R38): the nearest
      live PPR or Goat Pox dose 1 to JUVENILE_SECOND_DOSE_MIN_GAP_DAYS - 1
      (27) days from ``on``, either side, never on it (one handling), with
      its programme.

    Never a refusal. One statement (vaccine_dose_lines: live records, read by
    the evidence rule, by dose day)."""
    ids = sorted(set(animal_ids))
    if not ids or not gives.warns:
        return SpacingDoses({}, {}, {})
    spacing_reach = vaccine_deferrals.FMD_CLOSTRIDIAL_SPACING_DAYS - 1
    live_reach = JUVENILE_SECOND_DOSE_MIN_GAP_DAYS - 1
    reach = timedelta(days=live_reach if gives.gives_live else spacing_reach)
    fmd_near: dict[int, date] = {}
    clostridial_after: dict[int, tuple[date, str]] = {}
    live_near: dict[int, tuple[date, str]] = {}
    clostridial_order = vaccine_deferrals.FMD_CLOSTRIDIAL_PROGRAMMES
    live_order = (_PPR, _GOAT_POX)
    for line in await vaccine_dose_lines(db, farm_id, ids, upto=on + reach, since=on - reach):
        gap = (line.dose_day - on).days
        if gives.gives_clostridial and _FMD in line.programmes and abs(gap) <= spacing_reach:
            found = fmd_near.get(line.animal_id)
            if found is None or abs(gap) < abs((found - on).days):
                fmd_near[line.animal_id] = line.dose_day
        clostridial = _named(line.programmes, clostridial_order)
        if gives.gives_fmd and clostridial is not None and 1 <= gap <= spacing_reach:
            after = clostridial_after.get(line.animal_id)
            if after is None or gap < (after[0] - on).days:
                clostridial_after[line.animal_id] = (line.dose_day, clostridial)
        live = _named(line.programmes, live_order)
        if gives.gives_live and live is not None and 1 <= abs(gap) <= live_reach:
            near = live_near.get(line.animal_id)
            if near is None or abs(gap) < abs((near[0] - on).days):
                live_near[line.animal_id] = (line.dose_day, live)
    return SpacingDoses(fmd_near, clostridial_after, live_near)


async def fmd_doses_near(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], on: date
) -> dict[int, date]:
    """Each animal's live FMD dose day nearest to ``on`` less than
    FMD_CLOSTRIDIAL_SPACING_DAYS (7) days from it, before or after
    (dated-repeats-and-young-stock-guards; register CAL-FMD (3) read either
    way round, owner research item R33): the warning a record giving ET,
    ET + TT, tetanus or Black Quarter shows (spacing_doses_near's first
    family). The one deferral rule (FMD_CLOSTRIDIAL_SPACING) already keeps
    FMD a week after a clostridial dose; this is the other order, and never
    refuses."""
    found = await spacing_doses_near(
        db, farm_id, animal_ids, on, gives=RecordSpacing(gives_clostridial=True)
    )
    return dict(found.fmd_doses_near)


async def vaccine_dose_lines(
    db: AsyncSession,
    farm_id: int,
    animal_ids: Sequence[int],
    *,
    upto: date | None = None,
    since: date | None = None,
) -> list[VaccineDoseLine]:
    """These animals' live vaccine records with a dose day in [since, upto],
    by animal, dose day and id. One statement plus the templates."""
    ids = sorted(set(animal_ids))
    if not ids:
        return []
    linked = {
        int(template_id): str(name)
        for template_id, name in (
            await db.execute(select(VaccineTemplate.id, VaccineTemplate.name))
        ).all()
    }
    rows = await db.execute(
        select(
            HealthEvent.id,
            HealthEvent.animal_id,
            HealthEvent.date,
            HealthEvent.dosed_on,
            HealthEvent.schedule_template_id,
            HealthEvent.schedule_template_name,
            HealthEvent.product_name,
            HealthEvent.disease_target,
            HealthEvent.created_at,
            HealthEvent.given_before_purchase,
            HealthEvent.certificate_number,
            HealthEvent.seller_card_seen,
            HealthEvent.purchase_batch_id,
        )
        .where(
            HealthEvent.farm_id == farm_id,
            HealthEvent.animal_id.in_(ids),
            HealthEvent.type == HealthEventType.VACCINE.value,
            (
                func.coalesce(HealthEvent.dosed_on, HealthEvent.date) <= upto
                if upto is not None
                else true()
            ),
            (
                func.coalesce(HealthEvent.dosed_on, HealthEvent.date) >= since
                if since is not None
                else true()
            ),
            # hfu-09: a voided record neither defers nor settles a dose.
            live_health_event(),
        )
        .order_by(
            HealthEvent.animal_id,
            func.coalesce(HealthEvent.dosed_on, HealthEvent.date),
            HealthEvent.id,
        )
    )
    lines: list[VaccineDoseLine] = []
    for (
        event_id,
        animal_id,
        record_date,
        dosed_on,
        template_id,
        template_name,
        product,
        target,
        created_at,
        given_before_purchase,
        certificate_number,
        card_seen,
        batch_id,
    ) in rows.all():
        if animal_id is None:
            continue
        names = record_programme_names(
            linked=linked.get(int(template_id)) if template_id is not None else None,
            event_type=HealthEventType.VACCINE.value,
            schedule_template_name=template_name,
            product_name=product,
            disease_target=target,
            programmes=SEEDED_PROGRAMMES,
            seller_unverified=seller_unverified(
                given_before_purchase=bool(given_before_purchase),
                certificate_number=certificate_number,
                seller_card_seen=bool(card_seen),
            ),
        )
        lines.append(
            VaccineDoseLine(
                int(event_id),
                int(animal_id),
                record_date,
                dosed_on or record_date,
                frozenset(names),
                created_at,
                seller=bool(given_before_purchase),
                purchase_batch_id=int(batch_id) if batch_id is not None else None,
            )
        )
    return lines


def _bucket_as_of(day: date) -> ColumnElement[str]:
    """SQL twin of vaccine_deferrals.bucket_on for the correlated Animal."""
    latest_to = (
        select(BucketMove.to_bucket)
        .where(
            BucketMove.animal_id == Animal.id,
            BucketMove.farm_id == Animal.farm_id,
            BucketMove.effective_date <= day,
        )
        .order_by(
            BucketMove.effective_date.desc(), BucketMove.moved_at.desc(), BucketMove.id.desc()
        )
        .limit(1)
        .correlate(Animal)
        .scalar_subquery()
    )
    first_from = (
        select(BucketMove.from_bucket)
        .where(BucketMove.animal_id == Animal.id, BucketMove.farm_id == Animal.farm_id)
        .order_by(BucketMove.effective_date, BucketMove.moved_at, BucketMove.id)
        .limit(1)
        .correlate(Animal)
        .scalar_subquery()
    )
    return func.coalesce(latest_to, first_from, Animal.current_bucket)


def _market_ready_since(
    *,
    dob: date | None,
    created_on: date | None,
    moves: Sequence[BucketMoveFact],
    weights: Sequence[tuple[date, float]],
    day: date,
) -> date | None:
    """His first market-ready day of his current MALE_KIDS stay (R10 as
    revised, register CAL-BAKRID E), from dated facts on or before ``day``:
    the first day S from his latest move into MALE_KIDS on or before ``day``
    (else his created day) on which he is 8 months or older and his latest
    weighing on or before S is 24 kg or more. None when he is not in
    MALE_KIDS on ``day``, his birth date is unknown, or no such day exists.
    A later weigh-in under 24 kg or a withdrawal never restarts it."""
    if dob is None:
        return None
    ordered = sorted(moves, key=lambda move: move.effective_date)
    before = [move for move in ordered if move.effective_date <= day]
    if before:
        if before[-1].to_bucket != Bucket.MALE_KIDS.value:
            return None
    elif ordered and (ordered[0].from_bucket or ordered[0].to_bucket) != Bucket.MALE_KIDS.value:
        return None
    entries = [move.effective_date for move in before if move.to_bucket == Bucket.MALE_KIDS.value]
    stay_from = max(entries) if entries else (created_on or dob)
    of_age = add_months(dob, MEAT_SALE_AGE_MONTHS[0])
    weighed = sorted((on, kilograms) for on, kilograms in weights if on <= day)
    candidates = sorted({stay_from, of_age, *(on for on, _kilograms in weighed)})
    for candidate in candidates:
        if candidate < stay_from or candidate > day or candidate < of_age:
            continue
        as_of = [kilograms for on, kilograms in weighed if on <= candidate]
        if as_of and as_of[-1] >= MEAT_SALE_WEIGHT_KG[0]:
            return candidate
    return None


async def load_deferral_facts(
    db: AsyncSession,
    farm_id: int,
    animal_ids: Sequence[int],
    days: Sequence[date],
    programmes: Sequence[str | None],
    *,
    today: date,
    kind: ListKind,
    list_task: Task | None = None,
    market_holds: Mapping[int, tuple[tuple[date, date], ...]] | None = None,
    fmd_owed: Mapping[int, "OwedDose"] | None = None,
) -> dict[int, DeferralFacts]:
    """The one deferral rule's facts for these animals, for judging
    ``programmes`` (None: an unnamed vaccine) on ``days`` on a ``kind`` list
    (D2). A fixed number of set-based, farm-scoped statements whatever the
    herd's size; every HealthEvent read is live (hfu-09: vaccine_dose_lines,
    owed_doses). Each fact keeps its date, so the rule reads each day through
    its own day (I12): pen moves, services and their outcomes, kiddings and
    losses, adult PPR and clostridial doses by their dose day, the market rule
    as of each day, the Qurbani lots, non-voided marks and the disease holds
    (PLACED and CLEARED actions, an episode dated from its live suspicion
    record when earlier). The asks (pending clostridial duties, open rounds
    still asking one, the judged list's own) are read only when ``today`` is
    among ``days``; the current hold flags count on ``today`` only.

    The market inputs (RI2) are built here whenever FMD is judged on a
    market list (herd, kids', booster, owed), for the males in the sale
    stream on a judged day only (male, not kept as a sire, in MALE_KIDS by
    his moves): the register's four conditions per day
    (dashboard.fmd_sale_stock_clause), his live records' withdrawals, on an
    owed list his first market-ready day of the current stay, and his owed
    FMD chain's dated holds (one owed_doses call). ``market_holds``: only an
    owed caller passing the same owed_doses map (list_owed_session_candidates).

    Repair 1 of dated-repeats-and-young-stock-guards adds, each only when its
    rule can fire:

    * FMD-first (R37): when a clostridial or unnamed vaccine is judged, the
      males of a Qurbani lot F that the festival hold keeps on a judged day
      from fmd_first_from(F) to the catch-up eve get their FMD and
      clostridial dose days (from the same dose-lines read); when the farm's
      today is judged and falls from fmd_first_from(F) to Bakrid - 61, also
      the FMD asks listed for them (_listed_asks), the clostridial asks their
      FMD would wait for, and their owed FMD dose (``fmd_owed``: the caller's
      owed map, else the owed_doses call the spacing facts make).
    * The second-dose season (R39): when PPR, Goat Pox or an unnamed vaccine
      is judged on a herd-type list a person did not declare and a judged
      day falls in June to September, every judged animal's valid PPR and
      Goat Pox doses (both sexes, full history, the same dose-lines read)
      with the record date and whether it was juvenile, and one
      VaccineTemplate statement for the first-dose ages. The Bakrid reads
      go through this module's names, so a test that places no calendar
      loads no lot."""
    ids = sorted(set(animal_ids))
    judged = sorted(set(days))
    if not ids or not judged:
        return {}
    first, last = judged[0], judged[-1]
    wanted = set(programmes)
    needs_ppr = _PPR in wanted or None in wanted
    needs_fmd = _FMD in wanted or None in wanted
    # Repair 1 (R37): a clostridial or unnamed dose FMD-first may hold.
    needs_clostridial = None in wanted or bool(wanted & _CLOSTRIDIAL)
    # Repair 1 (R39): a herd round a person declared (no title key) is never
    # held by the season.
    owner_declared = kind == ListKind.HERD and list_task is not None and list_task.title_key is None
    needs_season = (
        (None in wanted or bool(wanted & _LIVE_COURSE))
        and kind in vaccine_deferrals.HERD_TYPE_LISTS
        and not owner_declared
        and any(day.month in JUVENILE_SECOND_DOSE_BLOCKED_MONTHS for day in judged)
    )
    farm = await db.get(Farm, farm_id)
    timezone_name = farm.timezone if farm is not None else "Asia/Kolkata"
    animals = (
        await db.execute(
            select(
                Animal.id,
                Animal.tag_number,
                Animal.sex,
                Animal.date_of_birth,
                Animal.estimated_dob,
                Animal.own_age_recorded_on,
                Animal.current_bucket,
                Animal.created_at,
                Animal.purchase_date,
                PurchaseBatch.date,
                Animal.movement_restricted,
                Animal.suspected_scheduled_disease,
                Animal.suspected_disease,
                Animal.retain_as_sire,
                Animal.purchase_batch_id,
                PurchaseBatch.protocol_anchor_date,
            )
            .outerjoin(
                PurchaseBatch,
                and_(
                    PurchaseBatch.id == Animal.purchase_batch_id,
                    PurchaseBatch.farm_id == Animal.farm_id,
                ),
            )
            .where(Animal.farm_id == farm_id, Animal.id.in_(ids))
        )
    ).all()
    base: dict[int, dict[str, Any]] = {}
    # quarantine-v2: the goats in their purchase batch's quarantine now, with
    # their batch's day 4 (the drench) and day 45 (the release).
    in_quarantine: dict[int, tuple[int, date, date]] = {}
    for (
        animal_id,
        tag,
        sex,
        born,
        estimated,
        own_age_on,
        bucket,
        created_at,
        purchase_date,
        batch_date,
        restricted,
        suspected,
        disease,
        retained,
        batch_id,
        anchor,
    ) in animals:
        quarantined = batch_id is not None and bucket == Bucket.QUARANTINE.value
        # R28: a purchase stub dated from its batch's average age, with no own
        # age recorded and no birth date, is of unknown age while in its
        # quarantine.
        dob = born or (None if quarantined and own_age_on is None else estimated)
        base[int(animal_id)] = {
            "animal_id": int(animal_id),
            "tag": tag,
            "sex": sex,
            "dob": dob,
            "current_bucket": bucket,
            "created_on": business_date(created_at, timezone_name)
            if created_at is not None
            else None,
            "purchase_on": batch_date or purchase_date,
            "held_now": bool(restricted or suspected),
            "held_now_disease": disease,
            "retain_as_sire": bool(retained),
            "quarantine_batch_id": int(batch_id) if batch_id is not None else None,
            "cohort_release_day": (
                (anchor or batch_date) + timedelta(days=QUARANTINE_RELEASE_DAY - 1)
                if batch_id is not None and batch_date is not None
                else None
            ),
            "today": today,
        }
        if quarantined and batch_date is not None:
            in_quarantine[int(animal_id)] = (
                int(batch_id),
                batch_date,
                (anchor or batch_date) + timedelta(days=QUARANTINE_DRENCH_DAY - 1),
            )
    if not base:
        return {}
    found = sorted(base)
    females = [animal_id for animal_id in found if base[animal_id]["sex"] == "F"]
    males = [animal_id for animal_id in found if base[animal_id]["sex"] == "M"]
    moves: dict[int, list[BucketMoveFact]] = {}
    for animal_id, effective, from_bucket, to_bucket in (
        await db.execute(
            select(
                BucketMove.animal_id,
                BucketMove.effective_date,
                BucketMove.from_bucket,
                BucketMove.to_bucket,
            )
            .where(BucketMove.farm_id == farm_id, BucketMove.animal_id.in_(found))
            .order_by(
                BucketMove.animal_id,
                BucketMove.effective_date,
                BucketMove.moved_at,
                BucketMove.id,
            )
        )
    ).all():
        moves.setdefault(int(animal_id), []).append(
            BucketMoveFact(effective, from_bucket, to_bucket)
        )
    kiddings: dict[int, list[tuple[date, int | None]]] = {}
    services: dict[int, list[Service]] = {}
    losses: dict[int, list[date]] = {}
    failed: dict[int, list[date]] = {}
    certified: dict[int, list[date]] = {}
    looks: dict[int, LatePregnantLook] = {}
    if females:
        for doe_id, kidded_on, record_id in (
            await db.execute(
                select(KiddingRecord.doe_id, KiddingRecord.date, KiddingRecord.breeding_record_id)
                .where(KiddingRecord.farm_id == farm_id, KiddingRecord.doe_id.in_(females))
                .order_by(KiddingRecord.doe_id, KiddingRecord.date)
            )
        ).all():
            kiddings.setdefault(int(doe_id), []).append(
                (kidded_on, int(record_id) if record_id is not None else None)
            )
        for (
            record_id,
            doe_id,
            served_on,
            expected,
            estimated,
            outcome,
            loss_date,
            result_date,
        ) in (
            await db.execute(
                select(
                    BreedingRecord.id,
                    BreedingRecord.doe_id,
                    BreedingRecord.breeding_date,
                    BreedingRecord.expected_kidding_date,
                    BreedingRecord.service_date_estimated,
                    BreedingRecord.outcome,
                    BreedingRecord.loss_date,
                    BreedingRecord.ultrasound_result_date,
                )
                .where(
                    BreedingRecord.farm_id == farm_id,
                    BreedingRecord.doe_id.in_(females),
                    BreedingRecord.outcome.in_(_SERVICE_OUTCOMES),
                    BreedingRecord.breeding_date <= last,
                )
                .order_by(BreedingRecord.doe_id, BreedingRecord.breeding_date)
            )
        ).all():
            doe = int(doe_id)
            own = kiddings.get(doe, [])
            linked_kid = next((on for on, linked_to in own if linked_to == record_id), None)
            later_kid = next((on for on, _linked in own if on >= served_on), None)
            lost_on = loss_date if outcome == BreedingOutcome.ABORTED.value else None
            failed_on = result_date if outcome == BreedingOutcome.FAILED.value else None
            services.setdefault(doe, []).append(
                Service(
                    service_date=served_on,
                    ekd=expected or served_on + timedelta(days=GOAT_PROFILE.gestation_days),
                    estimated=bool(estimated),
                    pending=outcome == BreedingOutcome.PENDING.value,
                    kidded_on=linked_kid or later_kid,
                    lost_on=lost_on,
                    failed_on=failed_on,
                )
            )
            if lost_on is not None:
                losses.setdefault(doe, []).append(lost_on)
            if failed_on is not None:
                failed.setdefault(doe, []).append(failed_on)
        # quarantine-v2 round B (R20, design 4 (e)): a bought female's
        # quarantine OPEN scan that certifies her open (transrectal, or
        # transabdominal 45+ days after her purchase, with the sexes kept
        # apart and no conception after the purchase in her batch) lifts the
        # purchase clause like a failed service's scan.
        from .test_results import certifying_open_scans

        for doe, days in (await certifying_open_scans(db, farm_id, list(females))).items():
            failed.setdefault(doe, []).extend(days)
            certified.setdefault(doe, []).extend(days)
        if needs_ppr:
            # Round B, repair 4: the vet's 'visibly late pregnant' tick at
            # arrival (no PPR while it stands, PPR_LATE_PREGNANCY).
            looks = await arrival_late_pregnant_looks(db, farm_id, females)
    # The Qurbani lots (read before the doses: FMD-first needs them).
    lots: dict[int, set[date]] = {}
    festivals = {
        festival
        for day in judged
        for festival in (
            vaccine_hold_bakrid(day, fmd=True),
            vaccine_hold_bakrid(day, fmd=False),
            festival_hold_bakrid(day),
        )
        if festival is not None
    }
    if males:
        for festival in sorted(festivals):
            for animal_id in (
                await db.execute(
                    select(Animal.id).where(
                        Animal.farm_id == farm_id,
                        Animal.id.in_(males),
                        qurbani_cohort(festival),
                    )
                )
            ).scalars():
                lots.setdefault(int(animal_id), set()).add(festival)
    # Repair 1 (R37): the lot males in their FMD-first days on a judged day
    # (the festival hold keeps them for F, from fmd_first_from(F) to the
    # catch-up eve), and those whose FMD-first week holds the farm's today.
    fmd_first: dict[int, set[date]] = {}
    if needs_clostridial:
        for animal_id, held_for in lots.items():
            for festival in held_for:
                if any(
                    fmd_first_from(festival) <= day < bakrid_catch_up_day(festival)
                    and festival_hold_bakrid(day) == festival
                    for day in judged
                ):
                    fmd_first.setdefault(animal_id, set()).add(festival)
    fmd_first_today = (
        sorted(
            animal_id
            for animal_id, held_for in fmd_first.items()
            if any(
                fmd_first_from(festival) <= today < no_fmd_from(festival) for festival in held_for
            )
        )
        if today in judged
        else []
    )
    adult_ppr: dict[int, list[date]] = {}
    clostridial: dict[int, list[date]] = {}
    fmd_doses: dict[int, list[date]] = {}
    live_doses: dict[int, list[LiveCourseDose]] = {}
    # dated-repeats-and-young-stock-guards (register Q6): on the kids' and
    # booster lists a clostridial dose given since the 1st of the judged
    # month holds FMD to the next month's kids' round.
    spacing_from = first - _SPACING_BACK
    if kind in vaccine_deferrals.KIDS_SPACING_LISTS:
        spacing_from = min(spacing_from, first.replace(day=1))
    if needs_ppr or needs_fmd or needs_season or fmd_first:
        # One read for every dose fact: the females' adult PPR doses (full
        # history), every judged goat's clostridial doses for FMD, the
        # FMD-first males' FMD and clostridial doses, and (both sexes, full
        # history) the season's live course doses.
        lines = await vaccine_dose_lines(
            db,
            farm_id,
            found if needs_fmd or needs_season or fmd_first else females,
            upto=last,
            since=None if needs_ppr or needs_season else spacing_from,
        )
        first_ages: dict[str, float | None] = {}
        if needs_season:
            first_ages = {
                str(name): (float(age) if age is not None else None)
                for name, age in (
                    await db.execute(
                        select(VaccineTemplate.name, VaccineTemplate.first_dose_age_months).where(
                            VaccineTemplate.name.in_(sorted(_LIVE_COURSE))
                        )
                    )
                ).all()
            }
        for line in lines:
            animal_id = line.animal_id
            if needs_ppr and _PPR in line.programmes and base[animal_id]["sex"] == "F":
                dob = base[animal_id]["dob"]
                if dob is None or dob <= add_months(
                    line.dose_day, -vaccine_deferrals.POSSIBLE_PREGNANCY_MIN_AGE_MONTHS
                ):
                    adult_ppr.setdefault(animal_id, []).append(line.dose_day)
            if (
                (needs_fmd or animal_id in fmd_first)
                and line.programmes & _CLOSTRIDIAL
                and line.dose_day >= spacing_from
            ):
                clostridial.setdefault(animal_id, []).append(line.dose_day)
            if (
                animal_id in fmd_first
                and _FMD in line.programmes
                and line.dose_day >= first - _SPACING_BACK
            ):
                fmd_doses.setdefault(animal_id, []).append(line.dose_day)
            if needs_season:
                dob = base[animal_id]["dob"]
                for programme in sorted(_LIVE_COURSE & line.programmes):
                    counts_from = valid_dose_from(programme, first_ages.get(programme), dob)
                    if counts_from is not None and line.record_date < counts_from:
                        continue
                    live_doses.setdefault(animal_id, []).append(
                        LiveCourseDose(
                            programme,
                            line.record_date,
                            dob is not None
                            and line.record_date < add_months(dob, JUVENILE_DOSE_MAX_AGE_MONTHS),
                        )
                    )
    asks: dict[int, list[ListedAsk]] = {}
    fmd_asks: dict[int, list[ListedAsk]] = {}
    if today in judged and (needs_fmd or fmd_first_today):
        for animal_id, ask in await _listed_asks(
            db,
            farm_id,
            found if needs_fmd else fmd_first_today,
            today=today,
            list_task=list_task,
            components=_CLOSTRIDIAL,
        ):
            asks.setdefault(animal_id, []).append(ask)
    if fmd_first_today:
        for animal_id, ask in await _listed_asks(
            db,
            farm_id,
            fmd_first_today,
            today=today,
            list_task=list_task,
            components=_FMD_ONLY,
        ):
            fmd_asks.setdefault(animal_id, []).append(ask)
    market_days: dict[int, set[date]] = {}
    since: dict[int, date] = {}
    withdrawals: dict[int, list[tuple[date, date]]] = {}
    holds: Mapping[int, tuple[tuple[date, date], ...]] = {}
    stream = (
        _sale_stream_males(base, moves, males, judged)
        if _FMD in wanted and kind in vaccine_deferrals.MARKET_READY_LISTS
        else []
    )
    if stream:
        for day in judged:
            bucket = Animal.current_bucket if day == today else _bucket_as_of(day)
            for animal_id in (
                await db.execute(
                    select(Animal.id).where(
                        Animal.farm_id == farm_id,
                        Animal.id.in_(stream),
                        fmd_sale_stock_clause(day, bucket=bucket),
                    )
                )
            ).scalars():
                market_days.setdefault(int(animal_id), set()).add(day)
        for animal_id, dosed, until in (
            await db.execute(
                select(
                    HealthEvent.animal_id,
                    func.coalesce(HealthEvent.dosed_on, HealthEvent.date),
                    HealthEvent.withdrawal_until,
                ).where(
                    HealthEvent.farm_id == farm_id,
                    HealthEvent.animal_id.in_(stream),
                    HealthEvent.withdrawal_until >= first,
                    func.coalesce(HealthEvent.dosed_on, HealthEvent.date) <= last,
                    live_health_event(),
                )
            )
        ).all():
            if animal_id is not None and until is not None:
                withdrawals.setdefault(int(animal_id), []).append((dosed, until))
        if kind == ListKind.OWED:
            weights: dict[int, list[tuple[date, float]]] = {}
            for animal_id, weighed_on, kilograms in (
                await db.execute(
                    select(WeightRecord.animal_id, WeightRecord.date, WeightRecord.weight_kg)
                    .where(
                        WeightRecord.farm_id == farm_id,
                        WeightRecord.animal_id.in_(stream),
                        WeightRecord.date <= last,
                    )
                    .order_by(WeightRecord.animal_id, WeightRecord.date, WeightRecord.id)
                )
            ).all():
                weights.setdefault(int(animal_id), []).append((weighed_on, float(kilograms)))
            for animal_id in stream:
                found_since = _market_ready_since(
                    dob=base[animal_id]["dob"],
                    created_on=base[animal_id]["created_on"],
                    moves=moves.get(animal_id, []),
                    weights=weights.get(animal_id, []),
                    day=last,
                )
                if found_since is not None:
                    since[animal_id] = found_since
        if market_holds is not None:
            holds = market_holds
        else:
            holds = {
                animal_id: dose.market_holds
                for (animal_id, _programme), dose in (
                    await owed_doses(db, farm_id, animal_ids=stream, programmes=[_FMD])
                ).items()
                if dose.market_holds
            }
    marks: dict[int, list[Mark]] = {}
    # quarantine-v2 (R25 (4)): a goat in batch quarantine's marks since her
    # purchase, each flagged when made on a batch step asking a live vaccine
    # (a batch list's re-check reads the earlier ones).
    marks_from = first - _LOOKBACK_FOR_MARKS
    batch_bought = [entry[1] for entry in in_quarantine.values()]
    if batch_bought:
        marks_from = min(marks_from, min(batch_bought))
    marked_task = aliased(Task)
    for animal_id, marked_on, signs, mark_id, task_key, task_batch in (
        await db.execute(
            select(
                VaccineFitnessMark.animal_id,
                VaccineFitnessMark.marked_on,
                VaccineFitnessMark.signs,
                VaccineFitnessMark.id,
                marked_task.title_key,
                marked_task.purchase_batch_id,
            )
            .outerjoin(
                marked_task,
                and_(
                    marked_task.id == VaccineFitnessMark.task_id,
                    marked_task.farm_id == VaccineFitnessMark.farm_id,
                ),
            )
            .where(
                VaccineFitnessMark.farm_id == farm_id,
                VaccineFitnessMark.animal_id.in_(found),
                VaccineFitnessMark.voided_at.is_(None),
                VaccineFitnessMark.marked_on >= marks_from,
                VaccineFitnessMark.marked_on <= last,
            )
            .order_by(VaccineFitnessMark.animal_id, VaccineFitnessMark.marked_on)
        )
    ).all():
        marks.setdefault(int(animal_id), []).append(
            Mark(
                marked_on,
                frozenset(signs or ()),
                int(mark_id),
                on_live_batch_duty=task_batch is not None and task_key in LIVE_VACCINE_STEP_KEYS,
            )
        )
    drench = (
        await quarantine_drench_facts(
            db, farm_id, in_quarantine, first=first, last=last, today=today
        )
        if in_quarantine and (wanted & set(QUARANTINE_DRENCH_GAP_PROGRAMMES) or None in wanted)
        else {}
    )
    actions = await _hold_actions(db, farm_id, found, timezone_name)
    # dated-repeats-and-young-stock-guards (register Q6): the animals whose FMD
    # is owed from a kids' or booster list's spacing hold (the month-later
    # spacing applies once), with the day that hold owes it from; repair 1
    # (R37): the FMD-first males' owed FMD dose, from the same owed map (the
    # caller's, else one owed_doses call).
    needs_spacing_owed = needs_fmd and kind in vaccine_deferrals.SPACING_LISTS
    owed_fmd: Mapping[int, OwedDose] = {}
    if needs_spacing_owed or fmd_first_today:
        owed_fmd = (
            fmd_owed
            if fmd_owed is not None
            else {
                animal_id: dose
                for (animal_id, _programme), dose in (
                    await owed_doses(db, farm_id, animal_ids=found, programmes=[_FMD])
                ).items()
            }
        )
    # The FMD-first males get them too: fmd_feasible_from reads every FMD hold
    # of theirs, a kids' month hold included.
    spacing_animals = set(found) if needs_spacing_owed else set(fmd_first_today)
    spacing_owed: dict[int, tuple[date, date | None]] = {
        animal_id: (dose.deferred_on, dose.give_from)
        for animal_id, dose in owed_fmd.items()
        if animal_id in spacing_animals
        and dose.reason == DeferralReason.FMD_CLOSTRIDIAL_SPACING.value
        and dose.anchor_kind in vaccine_deferrals.KIDS_SPACING_LISTS
    }
    owed_today = {
        animal_id: owed_fmd[animal_id] for animal_id in fmd_first_today if animal_id in owed_fmd
    }
    in_stream = set(stream)
    facts: dict[int, DeferralFacts] = {}
    for animal_id in found:
        values = base[animal_id]
        owed_dose = owed_today.get(animal_id)
        facts[animal_id] = DeferralFacts(
            **values,
            bucket_moves=tuple(moves.get(animal_id, ())),
            services=tuple(services.get(animal_id, ())),
            kiddings=tuple(on for on, _record in kiddings.get(animal_id, ())),
            losses=tuple(losses.get(animal_id, ())),
            failed_scans=tuple(failed.get(animal_id, ())),
            certified_open_scans=tuple(sorted(certified.get(animal_id, ()))),
            late_pregnant_look=looks.get(animal_id),
            adult_ppr_dose_days=tuple(adult_ppr.get(animal_id, ())),
            clostridial_dose_days=tuple(clostridial.get(animal_id, ())),
            clostridial_asks=tuple(asks.get(animal_id, ())),
            fmd_dose_days=tuple(fmd_doses.get(animal_id, ())),
            fmd_asks=tuple(fmd_asks.get(animal_id, ())),
            fmd_owed=owed_dose is not None,
            fmd_owed_from=owed_dose.give_from if owed_dose is not None else None,
            live_course_doses=tuple(live_doses.get(animal_id, ())),
            owner_declared_list=owner_declared,
            market_ready_days=frozenset(market_days.get(animal_id, ())),
            market_ready_since=since.get(animal_id),
            withdrawals=tuple(sorted(withdrawals.get(animal_id, ()))),
            qurbani_lots=frozenset(lots.get(animal_id, ())),
            marks=tuple(marks.get(animal_id, ())),
            holds=hold_spans(actions.get(animal_id, ())),
            market_holds=tuple(holds.get(animal_id, ())) if animal_id in in_stream else (),
            fmd_spacing_owed=animal_id in spacing_owed,
            fmd_spacing_hold=spacing_owed[animal_id][1] if animal_id in spacing_owed else None,
            fmd_spacing_hold_from=(
                spacing_owed[animal_id][0] if animal_id in spacing_owed else None
            ),
            drench_days=drench[animal_id].days if animal_id in drench else (),
            listed_drench_dues=drench[animal_id].listed_dues if animal_id in drench else (),
            drench_owed_from=drench[animal_id].owed_from if animal_id in drench else None,
            drench_owed_until=drench[animal_id].owed_until if animal_id in drench else None,
        )
    return facts


@dataclass(frozen=True)
class QuarantineDrenchFacts:
    """quarantine-v2 (R11): what the quarantine drench spacing reads of a goat
    in batch quarantine: her drench days near the days judged, the days she is
    still to be drenched by the PENDING drench steps (the farm's today only;
    quarantine_steps.coming_drenches: an overdue one with its own day, and her
    own re-drench after the shed's), and the span her quarantine drench is owed
    (from her batch's day 4, or the day
    she reaches the drench's age when that is by day 25, to the day of her
    protocol drench; None while still owed)."""

    days: tuple[date, ...] = ()
    listed_dues: tuple[date, ...] = ()
    owed_from: date | None = None
    owed_until: date | None = None


async def quarantine_drench_facts(
    db: AsyncSession,
    farm_id: int,
    in_quarantine: Mapping[int, tuple[int, date, date]],
    *,
    first: date,
    last: date,
    today: date,
) -> dict[int, QuarantineDrenchFacts]:
    """QuarantineDrenchFacts for the goats in batch quarantine
    (``in_quarantine``: animal -> (batch, purchase date, day 4)). Live
    records only; a seller's drench counts for the spacing (it is about the
    goat), never as her protocol drench."""
    from .quarantine_steps import (
        batch_duty_list,
        coming_drenches,
        drench_age_from,
        farm_drench_doses,
        protocol_drench,
        quarantine_dob,
        quarantine_goats,
    )

    ids = sorted(in_quarantine)
    if not ids:
        return {}
    dose_day = func.coalesce(HealthEvent.dosed_on, HealthEvent.date)
    near: dict[int, list[date]] = {}
    for animal_id, day in (
        await db.execute(
            select(HealthEvent.animal_id, dose_day).where(
                HealthEvent.farm_id == farm_id,
                HealthEvent.animal_id.in_(ids),
                live_health_event(),
                drench_record_clause(),
                dose_day >= first - timedelta(days=QUARANTINE_DRENCH_SPACING_DAYS - 1),
                dose_day <= last,
            )
        )
    ).all():
        if animal_id is not None:
            near.setdefault(int(animal_id), []).append(day)
    animals = {
        animal.id: animal
        for animal in (
            await db.execute(select(Animal).where(Animal.farm_id == farm_id, Animal.id.in_(ids)))
        ).scalars()
    }
    earliest = min(bought for _batch, bought, _day4 in in_quarantine.values())
    farm_doses = await farm_drench_doses(
        db, farm_id, ids, since=earliest + timedelta(days=1), upto=max(last, today)
    )
    batches = {
        batch.id: batch
        for batch in (
            await db.execute(
                select(PurchaseBatch).where(
                    PurchaseBatch.farm_id == farm_id,
                    PurchaseBatch.id.in_(sorted({entry[0] for entry in in_quarantine.values()})),
                )
            )
        ).scalars()
    }
    listed: dict[int, list[date]] = {}
    if first <= today <= last:
        steps = (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == farm_id,
                    Task.purchase_batch_id.in_(sorted(batches)),
                    Task.animal_id.is_(None),
                    Task.status == TaskStatus.PENDING.value,
                    Task.category == TaskCategory.DEWORMING.value,
                    # An overdue one is still owed (coming_drenches).
                    Task.due_date <= today + timedelta(days=QUARANTINE_DRENCH_SPACING_DAYS - 1),
                )
                .order_by(Task.id)
            )
        ).scalars()
        goats_of: dict[int, list[Animal]] = {}
        for step in steps:
            batch_id = int(step.purchase_batch_id or 0)
            if batch_id not in goats_of:
                goats_of[batch_id] = await quarantine_goats(db, farm_id, batch_id)
            duty = await batch_duty_list(db, step, goats_of[batch_id], max(today, step.due_date))
            for animal_id, due in coming_drenches(step, duty, today).items():
                if animal_id in in_quarantine:
                    listed.setdefault(animal_id, []).append(due)
    found: dict[int, QuarantineDrenchFacts] = {}
    for animal_id, (batch_id, bought, day4) in in_quarantine.items():
        animal = animals.get(animal_id)
        batch = batches.get(batch_id)
        owed_from: date | None = day4
        reached = drench_age_from(quarantine_dob(animal)) if animal is not None else None
        if reached is not None and reached > day4:
            # R7: a bought goat under 2 months that turns 2 months by day 25
            # gets the drench on the first handling day after, and is owed it
            # until then (repair 5); one that turns 2 months later has the kid
            # programme's weaning check after release.
            last_drench_day = day4 + timedelta(days=QUARANTINE_LATE_DRENCH_LAST_DAY - 4)
            owed_from = reached if reached <= last_drench_day else None
        owed_until: date | None = None
        for dose in farm_doses.get(animal_id, []):
            if dose.day <= bought:
                continue
            if protocol_drench(dose, batch_id):
                owed_until = dose.day
                break
        if batch is None:
            owed_from = None
        if owed_from is not None and owed_until is not None and owed_until <= owed_from:
            owed_from = None
        found[animal_id] = QuarantineDrenchFacts(
            days=tuple(sorted(near.get(animal_id, ()))),
            listed_dues=tuple(sorted(listed.get(animal_id, ()))),
            owed_from=owed_from,
            owed_until=owed_until,
        )
    return found


def _sale_stream_males(
    base: Mapping[int, Mapping[str, Any]],
    moves: Mapping[int, Sequence[BucketMoveFact]],
    males: Sequence[int],
    days: Sequence[date],
) -> list[int]:
    """The males in the sale stream's pen on a judged day (RI2): not kept as
    a sire and in MALE_KIDS that day by their moves
    (vaccine_deferrals.bucket_on). Only these get the market inputs."""
    found: list[int] = []
    for animal_id in males:
        values = base[animal_id]
        if values["retain_as_sire"]:
            continue
        pen = DeferralFacts(
            animal_id=animal_id,
            current_bucket=values["current_bucket"],
            bucket_moves=tuple(moves.get(animal_id, ())),
        )
        if any(vaccine_deferrals.bucket_on(pen, day) == Bucket.MALE_KIDS.value for day in days):
            found.append(animal_id)
    return found


async def _hold_actions(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], timezone_name: str
) -> dict[int, list[HoldAction]]:
    """These animals' PLACED and CLEARED movement_restriction_actions as the
    rule reads them (vaccine_deferrals.HoldAction): the version, the action,
    the farm-local day it was keyed in, and for a PLACED one its live
    suspicion record's date and the disease. The one read behind the rule's
    hold episodes and the open-holds banner (hold_spans, hold_since)."""
    ids = sorted(set(animal_ids))
    actions: dict[int, list[HoldAction]] = {}
    if not ids:
        return actions
    for animal_id, version, action, acted_at, disease, suspicion_on in (
        await db.execute(
            select(
                MovementRestrictionAction.animal_id,
                MovementRestrictionAction.restriction_version,
                MovementRestrictionAction.action,
                MovementRestrictionAction.acted_at,
                MovementRestrictionAction.disease_target,
                HealthEvent.date,
            )
            .outerjoin(
                HealthEvent,
                and_(
                    HealthEvent.farm_id == MovementRestrictionAction.farm_id,
                    HealthEvent.id == MovementRestrictionAction.health_event_id,
                    # hfu-09: a voided suspicion dates its episode from the
                    # day its PLACED action was keyed in.
                    live_health_event(),
                ),
            )
            .where(
                MovementRestrictionAction.farm_id == farm_id,
                MovementRestrictionAction.animal_id.in_(ids),
            )
        )
    ).all():
        actions.setdefault(int(animal_id), []).append(
            HoldAction(
                int(version),
                str(action),
                business_date(acted_at, timezone_name),
                suspicion_on=suspicion_on,
                disease=disease,
            )
        )
    return actions


async def _listed_asks(
    db: AsyncSession,
    farm_id: int,
    animal_ids: Sequence[int],
    *,
    today: date,
    list_task: Task | None,
    components: frozenset[str],
    reach: date | None = None,
) -> list[tuple[int, ListedAsk]]:
    """The doses of ``components`` listed for these animals on ``today`` (R7;
    repair 1, R37): their PENDING per-animal and batch vaccine duties giving
    one and due by today + 6 (any age: an abandoned duty asks while it stays
    PENDING), the open herd rounds still asking one, due from
    owing_round_horizon to today + 6, and the judged list's own ask (a round
    asking one of them of her). The clostridial asks FMD waits for
    (_clostridial_asks) and a Bakrid sale male's FMD asks his clostridial
    dose waits for, in FMD-first, read the same way.

    quarantine-v2 round A, repair 1: a batch step asks only the goats its own
    list holds on its dose day (batch_duty_list); a quarantine tetanus
    follow-up is never an ask (FMD_SPACING_EXEMPT_STEP_KEYS, INV5); and the
    catch-up planner reads the asks to its horizon (``reach``; default today
    + 6), projecting each onto the days it judges."""
    reach = reach if reach is not None else today + _LISTED_REACH
    skip_id = list_task.id if list_task is not None else None
    ids = list(animal_ids)
    found: list[tuple[int, ListedAsk]] = []
    own_duties = await db.execute(
        select(Task.id, Task.animal_id, Task.title, Task.category, Task.title_key, Task.due_date)
        .where(
            Task.farm_id == farm_id,
            Task.animal_id.in_(ids),
            Task.status == TaskStatus.PENDING.value,
            Task.category == TaskCategory.VACCINE.value,
            Task.due_date <= reach,
        )
        .order_by(Task.animal_id, Task.due_date, Task.id)
    )
    for task_id, animal_id, title, category, title_key, due in own_duties.all():
        if task_id == skip_id or animal_id is None:
            continue
        if set(programmes_given_by_task(title, category)) & components:
            found.append((int(animal_id), ListedAsk(due, "duty", int(task_id), title_key)))
    batch_duties = await db.execute(
        select(Task.id, Animal.id, Task.title, Task.category, Task.title_key, Task.due_date)
        .join(
            Animal,
            and_(
                Animal.farm_id == Task.farm_id, Animal.purchase_batch_id == Task.purchase_batch_id
            ),
        )
        .where(
            Task.farm_id == farm_id,
            Task.animal_id.is_(None),
            Task.purchase_batch_id.is_not(None),
            Task.status == TaskStatus.PENDING.value,
            Task.category == TaskCategory.VACCINE.value,
            Task.due_date <= reach,
            Animal.id.in_(ids),
            Animal.status == AnimalStatus.ACTIVE.value,
            Animal.current_bucket == Bucket.QUARANTINE.value,
        )
        .order_by(Animal.id, Task.due_date, Task.id)
    )
    batch_rows = [
        row
        for row in batch_duties.all()
        if row[0] != skip_id
        and row[4] not in FMD_SPACING_EXEMPT_STEP_KEYS
        and set(programmes_given_by_task(row[2], row[3])) & components
    ]
    # quarantine-v2: a batch step asks only the goats its own list holds
    # (batch_duty_list: a goat list's, a booster's due goats, those of valid
    # age), judged on the day it doses them.
    from .quarantine_steps import batch_duty_list, quarantine_goats

    step_lists: dict[int, set[int]] = {}
    goats_of: dict[int, list[Animal]] = {}
    for task_id in sorted({int(row[0]) for row in batch_rows}):
        duty = await db.get(Task, task_id)
        if duty is None or duty.purchase_batch_id is None:
            continue
        if duty.purchase_batch_id not in goats_of:
            goats_of[duty.purchase_batch_id] = await quarantine_goats(
                db, farm_id, duty.purchase_batch_id
            )
        listed_now = await batch_duty_list(
            db, duty, goats_of[duty.purchase_batch_id], max(today, duty.due_date)
        )
        step_lists[task_id] = set(listed_now.listed_ids)
    for task_id, animal_id, _title, _category, title_key, due in batch_rows:
        if int(animal_id) not in step_lists.get(int(task_id), set()):
            continue
        found.append((int(animal_id), ListedAsk(due, "batch", int(task_id), title_key)))
    horizon = owing_round_horizon(today)
    for component in sorted(components):
        target = aliased(HealthRoundTarget)
        other_round = aliased(HealthRound)
        other_task = aliased(Task)
        conditions: list[ColumnElement[bool]] = [
            target.farm_id == farm_id,
            target.animal_id.in_(ids),
            *_round_still_asks(component, target, other_round, other_task),
            other_task.due_date >= horizon,
            other_task.due_date <= reach,
        ]
        if skip_id is not None:
            conditions.append(other_task.id != skip_id)
        for animal_id, task_id, title_key, due in (
            await db.execute(
                select(target.animal_id, other_task.id, other_task.title_key, other_task.due_date)
                .where(*conditions)
                .order_by(target.animal_id, other_task.due_date, other_task.id)
            )
        ).all():
            found.append((int(animal_id), ListedAsk(due, "round", int(task_id), title_key)))
    if list_task is not None and is_herd_round(list_task):
        own_round = await db.get(HealthRound, list_task.id)
        asked = (
            [name for name in own_round.required_components if name in components]
            if own_round is not None
            else []
        )
        for component in asked:
            for animal_id in (
                await db.execute(
                    select(HealthRoundTarget.animal_id).where(
                        HealthRoundTarget.task_id == list_task.id,
                        HealthRoundTarget.animal_id.in_(ids),
                        ~exists().where(
                            HealthRoundExclusion.task_id == HealthRoundTarget.task_id,
                            HealthRoundExclusion.animal_id == HealthRoundTarget.animal_id,
                        ),
                        ~component_settled_clause(
                            component, HealthRoundTarget.task_id, HealthRoundTarget.animal_id
                        ),
                    )
                )
            ).scalars():
                found.append(
                    (
                        int(animal_id),
                        ListedAsk(list_task.due_date, "own", list_task.id, list_task.title_key),
                    )
                )
    return found


async def _clostridial_asks(
    db: AsyncSession,
    farm_id: int,
    animal_ids: Sequence[int],
    *,
    today: date,
    list_task: Task | None,
    reach: date | None = None,
) -> list[tuple[int, ClostridialAsk]]:
    """The clostridial doses listed for these animals on ``today`` (R7): the
    asks FMD waits for (_listed_asks over FMD_CLOSTRIDIAL_PROGRAMMES), due by
    ``reach`` (default today + 6; the catch-up planner's horizon)."""
    return await _listed_asks(
        db,
        farm_id,
        animal_ids,
        today=today,
        list_task=list_task,
        components=_CLOSTRIDIAL,
        reach=reach,
    )


async def vaccine_deferrals_for(
    db: AsyncSession,
    farm_id: int,
    animal_ids: Sequence[int],
    programmes: Sequence[str | None],
    day: date,
    kind: ListKind,
    *,
    today: date,
    round_due: date | None = None,
    list_task: Task | None = None,
    market_holds: Mapping[int, tuple[tuple[date, date], ...]] | None = None,
) -> dict[tuple[int, str | None], Deferral]:
    """{(animal, programme): Deferral} for the goats the rule defers on
    ``day`` on a ``kind`` list (programme None: an unnamed vaccine)."""
    facts = await load_deferral_facts(
        db,
        farm_id,
        animal_ids,
        [day],
        programmes,
        today=today,
        kind=kind,
        list_task=list_task,
        market_holds=market_holds,
    )
    found: dict[tuple[int, str | None], Deferral] = {}
    for animal_id, animal_facts in facts.items():
        for programme in programmes:
            deferral = deferral_for(animal_facts, programme, day, kind, round_due=round_due)
            if deferral is not None:
                found[(animal_id, programme)] = deferral
    return found


@dataclass(frozen=True)
class ListedDeferral:
    """One vaccine a list leaves a goat out of on a day: the stored row of
    that list (``stored``, dated ``deferred_on``) or the live rule's
    judgement."""

    programme: str | None
    deferral: Deferral
    stored: bool = False
    deferred_on: date | None = None


@dataclass(frozen=True)
class AnimalDeferrals:
    """Why a list leaves one goat out on a day (D6): the first deferral of
    each vaccine it gives her, and every reason any of them meets, in the
    rule's order (what a dose given anyway overrode)."""

    animal_id: int
    listed: tuple[ListedDeferral, ...]
    reasons: tuple[str, ...]

    def first(self) -> ListedDeferral:
        return self.listed[0]


async def list_deferrals(
    db: AsyncSession,
    farm_id: int,
    task: Task | None,
    animal_ids: Sequence[int],
    programmes: Sequence[str | None],
    day: date,
    *,
    today: date,
) -> dict[int, AnimalDeferrals]:
    """{animal: AnimalDeferrals} for the goats list ``task`` (None: an
    unlinked record) leaves out of ``programmes`` on ``day`` (D6, I1, I12).

    A goat is left out when a stored row of that list for one of the
    vaccines is dated on or before ``day`` (a herd round's or a batch duty's;
    a later row does not stop a dose given earlier), or when the one rule
    defers it live on ``day`` by the list's kind (facts dated on or before
    ``day``; the asks only when ``day`` is ``today``). A round judges with
    its due date (MARKET_READY_FMD); the loader builds the market holds."""
    ids = sorted(set(animal_ids))
    wanted = list(dict.fromkeys(programmes)) or [None]
    if not ids:
        return {}
    kind = list_kind_for_task(task)
    stored: dict[tuple[int, str], VaccineDeferral] = {}
    named = sorted(programme for programme in wanted if programme is not None)
    if task is not None and kind not in (ListKind.DUTY, ListKind.RECORD) and named:
        for row in (
            await db.execute(
                select(VaccineDeferral)
                .where(
                    VaccineDeferral.farm_id == farm_id,
                    VaccineDeferral.task_id == task.id,
                    VaccineDeferral.animal_id.in_(ids),
                    VaccineDeferral.programme.in_(named),
                    VaccineDeferral.deferred_on <= day,
                )
                .order_by(VaccineDeferral.id)
            )
        ).scalars():
            stored.setdefault((row.animal_id, row.programme), row)
    facts = await load_deferral_facts(
        db, farm_id, ids, [day], wanted, today=today, kind=kind, list_task=task
    )
    round_due = task.due_date if task is not None and is_herd_round(task) else None
    found: dict[int, AnimalDeferrals] = {}
    for animal_id in ids:
        animal_facts = facts.get(animal_id)
        listed: list[ListedDeferral] = []
        reasons: set[str] = set()
        for programme in wanted:
            kept = stored.get((animal_id, programme)) if programme is not None else None
            if kept is not None:
                listed.append(
                    ListedDeferral(programme, _stored_deferral(kept), True, kept.deferred_on)
                )
                reasons.add(kept.reason)
            live = (
                vaccine_deferrals.all_deferrals(
                    animal_facts, programme, day, kind, round_due=round_due
                )
                if animal_facts is not None
                else []
            )
            if live and kept is None:
                listed.append(ListedDeferral(programme, live[0]))
            reasons.update(deferral.reason.value for deferral in live)
        if listed:
            found[animal_id] = AnimalDeferrals(
                animal_id,
                tuple(listed),
                tuple(
                    reason.value
                    for reason in vaccine_deferrals.DEFERRAL_ORDER
                    if reason.value in reasons
                ),
            )
    return found


@dataclass(frozen=True)
class DiseaseHold:
    """An animal of the farm with an open disease hold (pa-01 (5))."""

    animal_id: int
    animal_tag: str
    current_bucket: str
    status: str
    disease: str | None
    since: date | None


async def open_disease_holds(
    db: AsyncSession, farm_id: int, *, limit: int = 10
) -> tuple[list[DiseaseHold], int]:
    """The farm's open disease holds (an animal with movement_restricted or
    suspected_scheduled_disease set, of any status), up to ``limit``, and
    how many there are: every vaccine review shows them (R22)."""
    held = and_(
        Animal.farm_id == farm_id,
        or_(Animal.movement_restricted.is_(True), Animal.suspected_scheduled_disease.is_(True)),
    )
    count = (await db.execute(select(func.count()).select_from(Animal).where(held))).scalar_one()
    if not count:
        return [], 0
    farm = await db.get(Farm, farm_id)
    timezone_name = farm.timezone if farm is not None else "Asia/Kolkata"
    rows = (
        (
            await db.execute(
                select(Animal).where(held).order_by(Animal.tag_number, Animal.id).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    # R25 (RI5): the 'since' of the open hold episode, exactly as the rule
    # reads it (hold_spans, hold_since); a legacy flag with no PLACED action
    # shows no date.
    business_today = today(timezone_name)
    actions = await _hold_actions(db, farm_id, [animal.id for animal in rows], timezone_name)
    started: dict[int, date] = {}
    for animal_id, animal_actions in actions.items():
        since = hold_since(hold_spans(animal_actions), business_today)
        if since is not None:
            started[animal_id] = since
    return (
        [
            DiseaseHold(
                animal.id,
                animal.tag_number,
                animal.current_bucket,
                animal.status,
                animal.suspected_disease or animal.restriction_reason,
                started.get(animal.id),
            )
            for animal in rows
        ],
        int(count),
    )


async def _unsettled_round_units(
    db: AsyncSession, round_: HealthRound, animal_ids: Sequence[int] | None
) -> dict[int, list[str]]:
    """{animal: [component, ...]} of the round's non-excluded targets whose
    unit is neither covered nor deferred, nor ended by a person's decision on
    another list (RI12: a row written there would owe a dose the decision
    ended)."""
    query = select(HealthRoundTarget.animal_id).where(
        HealthRoundTarget.task_id == round_.task_id,
        ~exists().where(
            HealthRoundExclusion.task_id == HealthRoundTarget.task_id,
            HealthRoundExclusion.animal_id == HealthRoundTarget.animal_id,
        ),
    )
    if animal_ids is not None:
        query = query.where(HealthRoundTarget.animal_id.in_(sorted(set(animal_ids))))
    targets = [int(animal_id) for animal_id in (await db.execute(query)).scalars()]
    if not targets:
        return {}
    settled: dict[int, set[str]] = {}
    for animal_id, component in (
        await db.execute(
            select(HealthRoundCoverage.animal_id, HealthRoundCoverage.component).where(
                HealthRoundCoverage.task_id == round_.task_id,
                HealthRoundCoverage.animal_id.in_(targets),
            )
        )
    ).all():
        settled.setdefault(int(animal_id), set()).add(component)
    for animal_id, programme in (
        await db.execute(
            select(VaccineDeferral.animal_id, VaccineDeferral.programme).where(
                VaccineDeferral.task_id == round_.task_id,
                VaccineDeferral.animal_id.in_(targets),
            )
        )
    ).all():
        settled.setdefault(int(animal_id), set()).add(programme)
    for animal_id, component in await decided_units(db, round_, targets):
        settled.setdefault(animal_id, set()).add(component)
    units: dict[int, list[str]] = {}
    for animal_id in targets:
        lacking = [
            name for name in round_.required_components if name not in settled.get(animal_id, set())
        ]
        if lacking:
            units[animal_id] = lacking
    return units


async def _insert_deferral_rows(db: AsyncSession, values: Sequence[dict[str, Any]]) -> int:
    """Insert author-less deferral rows (ON CONFLICT DO NOTHING) in a
    savepoint: a refused row is logged and never fails the sweep or the
    route (R23)."""
    if not values:
        return 0
    try:
        async with db.begin_nested():
            inserted = await db.execute(
                pg_insert(VaccineDeferral)
                .values(list(values))
                .on_conflict_do_nothing(constraint="uq_vaccine_deferrals_unit")
                .returning(VaccineDeferral.id)
            )
            return len(inserted.scalars().all())
    except DBAPIError:
        _logger.exception("vaccine deferral rows refused; the list keeps asking them")
        return 0


def _row_values(
    *,
    farm_id: int,
    task_id: int,
    round_task_id: int | None,
    animal_id: int,
    programme: str,
    deferral: Deferral,
    day: date,
) -> dict[str, Any]:
    return {
        "farm_id": farm_id,
        "task_id": task_id,
        "round_task_id": round_task_id,
        "animal_id": animal_id,
        "programme": programme,
        "reason": deferral.reason.value,
        "deferred_on": day,
        "give_from": deferral.give_from,
        "give_from_estimated": deferral.estimated,
        "detail": dict(deferral.detail),
        "recorded_at": utcnow(),
    }


async def apply_round_deferrals(
    db: AsyncSession,
    task: Task,
    round_: HealthRound,
    day: date,
    *,
    today: date,
    animal_ids: Sequence[int] | None = None,
) -> int:
    """Write the rule's rows for a VACCINE herd round's unsettled units (D5).

    Each non-excluded target's components that are neither covered nor
    deferred are judged on ``day`` by the round's list kind, with the
    round's due date (MARKET_READY_FMD's '60 days after the round'); every
    deferred one gets its author-less row (ON CONFLICT DO NOTHING). Called by
    the snapshot after its pre-credit (cadence, a start, catch-ups and owed
    rounds), an explicit addition, the release join, the refresh and a
    fitness mark. A DEWORMING round is never deferred. quarantine-v2 round A,
    repair 1 (INV3): the row is stored_deferral_for's, so a reason that holds
    only today (RELEASED_TODAY) is never stored: the round leaves a goat
    released today out live, and asks her from the next day. Returns how
    many rows it wrote."""
    if task.category != TaskCategory.VACCINE.value or not is_herd_round(task):
        return 0
    units = await _unsettled_round_units(db, round_, animal_ids)
    if not units:
        return 0
    kind = list_kind_for_task(task)
    facts = await load_deferral_facts(
        db,
        task.farm_id,
        sorted(units),
        [day],
        round_.required_components,
        today=today,
        kind=kind,
        list_task=task,
    )
    values: list[dict[str, Any]] = []
    for animal_id, components in sorted(units.items()):
        animal_facts = facts.get(animal_id)
        if animal_facts is None:
            continue
        for component in components:
            # quarantine-v2 repair 1 (INV3): a live-only reason (RELEASED_TODAY)
            # is never stored; the live rule leaves her out today.
            deferral = stored_deferral_for(
                animal_facts, component, day, kind, round_due=task.due_date
            )
            if deferral is not None:
                values.append(
                    _row_values(
                        farm_id=task.farm_id,
                        task_id=task.id,
                        round_task_id=task.id,
                        animal_id=animal_id,
                        programme=component,
                        deferral=deferral,
                        day=day,
                    )
                )
    return await _insert_deferral_rows(db, values)


async def refresh_round_deferrals(
    db: AsyncSession, farm_id: int, today: date
) -> tuple[int, list[Task]]:
    """Defer, on ``today``, the units of the farm's open VACCINE herd rounds
    whose reason began after the round took the goat in (a hold placed
    mid-round, a doe entering her quiet period, a fitness mark on another
    list), owed rounds included (D5).

    M12 locking: the candidates are judged without locks, then their animals
    are locked FOR KEY SHARE SKIP LOCKED in ascending id and the round's task
    FOR UPDATE SKIP LOCKED (a goat or round another writer holds waits for
    the next sweep: no deadlock), and the units still unsettled are judged
    again and written. Returns (rows written, rounds now complete); the
    caller closes those, attributed to nobody."""
    rounds = (
        await db.execute(
            select(Task, HealthRound)
            .join(
                HealthRound,
                and_(HealthRound.task_id == Task.id, HealthRound.farm_id == Task.farm_id),
            )
            .where(
                Task.farm_id == farm_id,
                Task.status == TaskStatus.PENDING.value,
                Task.category == TaskCategory.VACCINE.value,
                Task.animal_id.is_(None),
                Task.purchase_batch_id.is_(None),
            )
            .order_by(Task.id)
        )
    ).all()
    inserted = 0
    completed: list[Task] = []
    for task, round_ in rounds:
        units = await _unsettled_round_units(db, round_, None)
        if not units:
            continue
        kind = list_kind_for_task(task)
        facts = await load_deferral_facts(
            db,
            farm_id,
            sorted(units),
            [today],
            round_.required_components,
            today=today,
            kind=kind,
            list_task=task,
        )
        candidates = sorted(
            animal_id
            for animal_id, components in units.items()
            if animal_id in facts
            and any(
                stored_deferral_for(
                    facts[animal_id], component, today, kind, round_due=task.due_date
                )
                for component in components
            )
        )
        if not candidates:
            continue
        locked = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.farm_id == farm_id, Animal.id.in_(candidates))
                    .order_by(Animal.id)
                    .with_for_update(read=True, key_share=True, skip_locked=True, of=Animal)
                )
            ).scalars()
        )
        if not locked:
            continue
        held_task = (
            await db.execute(
                select(Task.id)
                .where(Task.id == task.id, Task.status == TaskStatus.PENDING.value)
                .with_for_update(skip_locked=True)
            )
        ).scalar_one_or_none()
        if held_task is None:
            continue
        written = await apply_round_deferrals(
            db, task, round_, today, today=today, animal_ids=locked
        )
        inserted += written
        if written and await round_is_complete(db, round_):
            completed.append(task)
    return inserted, completed


def batch_deferral_programmes(task: Task) -> tuple[str, ...]:
    """The vaccines a purchase batch's protocol duty gives, as its deferral
    rows name them (D6 (b)): batch_duty_programmes, plus Tetanus on an
    ET + TT step's combined vial."""
    templates, combined = batch_duty_programmes(task.title, task.category)
    if task.category != TaskCategory.VACCINE.value:
        return ()
    if combined and TETANUS_TEMPLATE not in templates:
        return (*templates, TETANUS_TEMPLATE)
    return tuple(templates)


async def batch_duty_deferrals(
    db: AsyncSession,
    task: Task,
    animal_ids: Sequence[int],
    day: date,
    *,
    today: date,
) -> dict[int, list[tuple[str, Deferral]]]:
    """The batch duty's animals the rule defers on ``day`` (a BATCH list),
    each with every programme of the duty it defers and why: stored rows of
    the duty dated on or before ``day``, then the live rule (R14, D6 (b))."""
    programmes = batch_deferral_programmes(task)
    ids = sorted(set(animal_ids))
    if not programmes or not ids:
        return {}
    found: dict[int, list[tuple[str, Deferral]]] = {}
    stored = await db.execute(
        select(VaccineDeferral).where(
            VaccineDeferral.farm_id == task.farm_id,
            VaccineDeferral.task_id == task.id,
            VaccineDeferral.animal_id.in_(ids),
            VaccineDeferral.deferred_on <= day,
        )
    )
    for row in stored.scalars():
        found.setdefault(row.animal_id, []).append((row.programme, _stored_deferral(row)))
    facts = await load_deferral_facts(
        db,
        task.farm_id,
        ids,
        [day],
        list(programmes),
        today=today,
        kind=ListKind.BATCH,
        list_task=task,
    )
    for animal_id, animal_facts in facts.items():
        have = {programme for programme, _deferral in found.get(animal_id, [])}
        for programme in programmes:
            if programme in have:
                continue
            deferral = deferral_for(animal_facts, programme, day, ListKind.BATCH)
            if deferral is not None:
                found.setdefault(animal_id, []).append((programme, deferral))
    return found


def _stored_deferral(row: VaccineDeferral) -> Deferral:
    return Deferral(
        DeferralReason(row.reason),
        row.give_from,
        estimated=row.give_from_estimated,
        detail=dict(row.detail or {}),
    )


async def apply_batch_deferrals(
    db: AsyncSession,
    task: Task,
    deferred: Mapping[int, Sequence[tuple[str, Deferral]]],
    day: date,
) -> int:
    """Write the batch duty's author-less rows for the goats it left out (R14)."""
    values = [
        _row_values(
            farm_id=task.farm_id,
            task_id=task.id,
            round_task_id=None,
            animal_id=animal_id,
            programme=programme,
            deferral=deferral,
            day=day,
        )
        for animal_id, items in sorted(deferred.items())
        for programme, deferral in items
    ]
    return await _insert_deferral_rows(db, values)


# ---------------------------------------------------------------------------
# Owed doses (D7, R12): the one definition
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class OwedDose:
    """A dose the rule deferred, or a hand exclusion of kind OTHER left owed.

    ``anchor_*``: her standing anchor (owed_anchors: the latest live source,
    a deferral row of a non-owed list or an OTHER exclusion on a non-owed
    VACCINE herd round, of a list no person skipped and holding no ending
    exclusion of her, by (deferred_on, id), that no person's waiver has
    ended). ``reason`` is the row's DeferralReason, or EXCLUDED.
    ``market_holds``: the sorted (deferred_on, give_from) of her chain's
    MARKET_READY_FMD rows dated after ``chain_since`` on live source lists
    (an owed round's own re-deferral rows are derivative and never count):
    the rule's dated hold (vaccine_deferrals.held_until). ``festivals``: the
    Bakrid festivals her chain's BAKRID rows held the dose for;
    ``chain_since``: her last live dose of the programme, by dose day."""

    animal_id: int
    programme: str
    anchor_row_id: int | None
    anchor_task_id: int
    anchor_kind: ListKind
    anchor_title_key: str | None
    reason: str
    deferred_on: date
    give_from: date | None
    market_holds: tuple[tuple[date, date], ...] = ()
    festivals: frozenset[date] = frozenset()
    chain_since: date | None = None


@dataclass(frozen=True)
class _Source:
    animal_id: int
    programme: str
    task: Task
    row_id: int | None
    reason: str
    deferred_on: date
    give_from: date | None
    detail: Mapping[str, Any]
    recorded_at: datetime


@dataclass(frozen=True)
class _OwedSources:
    """What owed_anchors and owed_doses read: the source rows (non-owed
    lists' deferral rows and OTHER exclusions, never for a vaccine whose ask
    a decision on another list had already ended there), every chain row
    (owed rounds' re-deferrals too), the (task, animal) pairs holding an ending
    exclusion, and the waivers: {(animal, programme): the latest farm-local
    day a person ended her dose of it} (a NOT_ELIGIBLE or NO_DOSE_OWED
    exclusion of her on any VACCINE herd round, owed or not, for a vaccine
    of that round she has no coverage of there)."""

    sources: tuple[_Source, ...]
    chain_rows: tuple[_Source, ...]
    ending: frozenset[tuple[int, int]]
    waived_until: Mapping[tuple[int, str], date]

    def live(self, source: _Source) -> bool:
        """A source that still owes: its list was not SKIPPED by a person (a
        list the system skipped keeps owing) and holds no ending exclusion
        of her. A list's skip or ending exclusion ends only the doses that
        list left out: an earlier live list's still stands."""
        if source.task.status == TaskStatus.SKIPPED.value and source.task.skipped_by_id is not None:
            return False
        return (source.task.id, source.animal_id) not in self.ending

    def waived(self, source: _Source) -> bool:
        """A person ended her dose of the source's vaccine on or after its
        day ('Not eligible', or the owner's 'No dose owed', on whichever list
        it was recorded): every source of that vaccine dated up to then is
        settled, so the anchor never falls back past the decision (R12,
        R26)."""
        until = self.waived_until.get((source.animal_id, source.programme))
        return until is not None and until >= source.deferred_on


async def _exclusions_on_ended_asks(
    db: AsyncSession,
    farm_id: int,
    exclusions: Sequence[tuple[HealthRoundExclusion, Task, list[str]]],
    wanted: Sequence[str] | None,
) -> set[tuple[int, int, str]]:
    """The (task, animal, component) units of these exclusions (OTHER, on
    non-owed VACCINE herd rounds) whose ask a person's 'Not eligible' or 'No
    dose owed' on another list had already ended when the exclusion was
    recorded (RI12, verification round 4): ended_by_decision_clause for the
    exclusion's own target, as of the exclusion's recorded_at. A decision
    recorded after the exclusion settles it by its day instead
    (_OwedSources.waived), and a list that took her in after the decision
    asked again, so its exclusion still owes. One statement."""
    asked_units: dict[str, set[tuple[int, int]]] = {}
    for exclusion, task, components in exclusions:
        for component in components:
            if wanted is None or component in wanted:
                asked_units.setdefault(component, set()).add((task.id, exclusion.animal_id))
    if not asked_units:
        return set()
    selects = [
        select(
            HealthRoundExclusion.task_id.label("task_id"),
            HealthRoundExclusion.animal_id.label("animal_id"),
            literal(component, Text).label("component"),
        ).where(
            HealthRoundExclusion.farm_id == farm_id,
            HealthRoundExclusion.task_id.in_(sorted({task_id for task_id, _animal in units})),
            HealthRoundExclusion.animal_id.in_(sorted({animal_id for _task, animal_id in units})),
            ended_by_decision_clause(
                component,
                HealthRoundExclusion.task_id,
                HealthRoundExclusion.animal_id,
                as_of=HealthRoundExclusion.recorded_at,
            ),
        )
        for component, units in sorted(asked_units.items())
    ]
    statement = selects[0] if len(selects) == 1 else union_all(*selects)
    return {
        (int(task_id), int(animal_id), str(component))
        for task_id, animal_id, component in (await db.execute(statement)).all()
        if (int(task_id), int(animal_id)) in asked_units[str(component)]
    }


async def _owed_sources(
    db: AsyncSession,
    farm_id: int,
    *,
    animal_ids: Sequence[int] | None,
    programmes: Sequence[str] | None,
) -> _OwedSources | None:
    """The owed rule's source reads for the farm's ACTIVE animals (R12)."""
    farm = await db.get(Farm, farm_id)
    timezone_name = farm.timezone if farm is not None else "Asia/Kolkata"
    animal_filter: list[ColumnElement[bool]] = [
        Animal.farm_id == farm_id,
        Animal.status == AnimalStatus.ACTIVE.value,
    ]
    if animal_ids is not None:
        ids = sorted(set(animal_ids))
        if not ids:
            return None
        animal_filter.append(Animal.id.in_(ids))
    wanted = sorted(set(programmes)) if programmes is not None else None
    if wanted is not None and not wanted:
        return None
    sources: list[_Source] = []
    chain_rows: list[_Source] = []
    for row, task in (
        await db.execute(
            select(VaccineDeferral, Task)
            .join(
                Task,
                and_(Task.id == VaccineDeferral.task_id, Task.farm_id == VaccineDeferral.farm_id),
            )
            .join(
                Animal,
                and_(
                    Animal.id == VaccineDeferral.animal_id,
                    Animal.farm_id == VaccineDeferral.farm_id,
                ),
            )
            .where(
                VaccineDeferral.farm_id == farm_id,
                *animal_filter,
                (VaccineDeferral.programme.in_(wanted) if wanted is not None else true()),
            )
            .order_by(VaccineDeferral.animal_id, VaccineDeferral.deferred_on, VaccineDeferral.id)
        )
    ).all():
        source = _Source(
            row.animal_id,
            row.programme,
            task,
            row.id,
            row.reason,
            row.deferred_on,
            row.give_from,
            dict(row.detail or {}),
            row.recorded_at,
        )
        chain_rows.append(source)
        if not is_owed_session_round(task):
            sources.append(source)
    excluded_rows = (
        await db.execute(
            select(HealthRoundExclusion, Task, HealthRound.required_components)
            .join(
                Task,
                and_(
                    Task.id == HealthRoundExclusion.task_id,
                    Task.farm_id == HealthRoundExclusion.farm_id,
                ),
            )
            .join(HealthRound, HealthRound.task_id == HealthRoundExclusion.task_id)
            .join(
                Animal,
                and_(
                    Animal.id == HealthRoundExclusion.animal_id,
                    Animal.farm_id == HealthRoundExclusion.farm_id,
                ),
            )
            .where(
                HealthRoundExclusion.farm_id == farm_id,
                Task.category == TaskCategory.VACCINE.value,
                Task.animal_id.is_(None),
                Task.purchase_batch_id.is_(None),
                *animal_filter,
            )
        )
    ).all()
    ending: set[tuple[int, int]] = set()
    other_exclusions: list[tuple[HealthRoundExclusion, Task, list[str]]] = []
    # R12, R26 (verification round 2): a person's 'Not eligible' or 'No dose
    # owed' ends her owed dose of the round's uncovered vaccines wherever it
    # is recorded, an owed round or not, so no older list's source owes it
    # again.
    waiver_exclusions: list[tuple[HealthRoundExclusion, Task, list[str]]] = []
    for exclusion, task, components in excluded_rows:
        if exclusion.exclusion_kind in ENDING_EXCLUSION_KINDS:
            ending.add((task.id, exclusion.animal_id))
            if exclusion.exclusion_kind in WAIVER_EXCLUSION_KINDS:
                waiver_exclusions.append((exclusion, task, list(components)))
        elif not is_owed_session_round(task):
            other_exclusions.append((exclusion, task, list(components)))
    covered: set[tuple[int, int, str]] = set()
    if other_exclusions or waiver_exclusions:
        covered = {
            (int(task_id), int(animal_id), component)
            for task_id, animal_id, component in (
                await db.execute(
                    select(
                        HealthRoundCoverage.task_id,
                        HealthRoundCoverage.animal_id,
                        HealthRoundCoverage.component,
                    ).where(
                        HealthRoundCoverage.farm_id == farm_id,
                        HealthRoundCoverage.task_id.in_(
                            sorted(
                                {
                                    task.id
                                    for _exclusion, task, _c in (
                                        *other_exclusions,
                                        *waiver_exclusions,
                                    )
                                }
                            )
                        ),
                    )
                )
            ).all()
        }
    waived_until: dict[tuple[int, str], date] = {}
    for exclusion, task, components in waiver_exclusions:
        waived_on = business_date(exclusion.recorded_at, timezone_name)
        for component in components:
            if wanted is not None and component not in wanted:
                continue
            if (task.id, exclusion.animal_id, component) in covered:
                continue
            key = (exclusion.animal_id, component)
            if key not in waived_until or waived_on > waived_until[key]:
                waived_until[key] = waived_on
    # Verification round 4 (RI12): an OTHER exclusion recorded on a list
    # whose ask for a vaccine a person's decision on another list had
    # already ended owes nothing for that vaccine, exactly as that ended ask
    # gets no deferral row (_unsettled_round_units): the crew left out a goat
    # the list no longer asked for it, and a source there would owe the dose
    # the decision ended (the round's other vaccines are still owed).
    ended_before = (
        await _exclusions_on_ended_asks(db, farm_id, other_exclusions, wanted)
        if other_exclusions
        else set()
    )
    for exclusion, task, components in other_exclusions:
        for component in components:
            if wanted is not None and component not in wanted:
                continue
            if (task.id, exclusion.animal_id, component) in covered:
                continue
            if (task.id, exclusion.animal_id, component) in ended_before:
                continue
            source = _Source(
                exclusion.animal_id,
                component,
                task,
                None,
                EXCLUDED_REASON,
                business_date(exclusion.recorded_at, timezone_name),
                None,
                {},
                exclusion.recorded_at,
            )
            sources.append(source)
            chain_rows.append(source)
    return _OwedSources(tuple(sources), tuple(chain_rows), frozenset(ending), waived_until)


def _standing_anchors(found: _OwedSources) -> dict[tuple[int, str], _Source]:
    """{(animal, programme): her standing anchor} (R12, I3): her latest live
    source by (deferred_on, id), unless a person's waiver dated on or after
    it ended her dose of that vaccine. A person's skip or ending exclusion of
    one list ends only the doses that list left out, so an earlier live
    list's source stands again; a waiver ends every source dated up to it,
    so the anchor never falls back past a 'Not eligible' or 'No dose owed'
    decision."""
    anchors: dict[tuple[int, str], _Source] = {}
    for source in found.sources:
        if not found.live(source):
            continue
        key = (source.animal_id, source.programme)
        current = anchors.get(key)
        if current is None or (source.deferred_on, source.row_id or 0) >= (
            current.deferred_on,
            current.row_id or 0,
        ):
            anchors[key] = source
    return {key: source for key, source in anchors.items() if not found.waived(source)}


async def owed_anchors(
    db: AsyncSession,
    farm_id: int,
    *,
    animal_ids: Sequence[int] | None = None,
    programmes: Sequence[str] | None = None,
) -> dict[tuple[int, str], _Source]:
    """{(animal, programme): her standing owed-dose anchor}, settled by a
    dose or coverage or not (RI10): her latest live source (a deferral row
    of a non-owed VACCINE list, or an OTHER exclusion on a non-owed VACCINE
    herd round, of a list no person skipped and holding no ending exclusion
    of her) that no waiver ended (_standing_anchors). The one anchor
    owed_doses and an owed round's own credit (precredit_owed_session_coverage,
    the owed branch of credited_dose_ids) settle against
    (dose_settles_anchor)."""
    found = await _owed_sources(db, farm_id, animal_ids=animal_ids, programmes=programmes)
    return _standing_anchors(found) if found is not None else {}


async def _doses_settle_anchor(
    db: AsyncSession, anchor: _Source, lines: Sequence[VaccineDoseLine]
) -> bool:
    if any(line.dose_day >= anchor.deferred_on for line in lines):
        return True
    late = [
        line
        for line in lines
        if line.dose_day < anchor.deferred_on and line.created_at > anchor.recorded_at
    ]
    return bool(late) and await _anchor_admits(db, anchor, late)


async def dose_settles_anchor(db: AsyncSession, anchor: _Source, line: VaccineDoseLine) -> bool:
    """Whether a live dose of the anchor's programme settles her owed dose
    (RI10, R12): dosed on or after the anchor's day, or an earlier dose
    entered after the anchor (a camp slip entered late) that the anchor
    list's own credit admits as of its day (_anchor_admits)."""
    return await _doses_settle_anchor(db, anchor, [line])


async def owed_doses(
    db: AsyncSession,
    farm_id: int,
    *,
    animal_ids: Sequence[int] | None = None,
    programmes: Sequence[str] | None = None,
) -> dict[tuple[int, str], OwedDose]:
    """{(animal, programme): OwedDose} of the farm's ACTIVE animals (R12, I3).

    The anchor is her latest live source (owed_anchors: a deferral row of a
    non-owed VACCINE list, a herd-type round or a batch duty, or an
    exclusion of kind OTHER on a non-owed VACCINE herd round for a declared
    component she has no coverage of there and whose ask there no person's
    decision on another list had already ended when it was recorded
    (_exclusions_on_ended_asks), dated the farm-local day it was
    recorded). A list SKIPPED by a person, or holding an exclusion of her of
    an ending kind, owes none of the doses it left out; an earlier live
    list's dose still stands. It is settled by coverage on its own list, a
    live dose that settles it (dose_settles_anchor: on or after its day, or
    an earlier dose entered late that its list's own credit admits as of its
    day), or a waiver: a NOT_ELIGIBLE or NO_DOSE_OWED exclusion of her on any
    VACCINE herd round, owed or not, for the programme (uncovered there),
    recorded on or after the anchor's day, which settles every older source
    too (_standing_anchors). Skipping an owed round, or excluding her from
    one with OTHER, leaves her dose owed."""
    found = await _owed_sources(db, farm_id, animal_ids=animal_ids, programmes=programmes)
    if found is None:
        return {}
    anchors = _standing_anchors(found)
    if not anchors:
        return {}
    animals = sorted({animal_id for animal_id, _programme in anchors})
    lines = await vaccine_dose_lines(db, farm_id, animals)
    doses_of: dict[tuple[int, str], list[VaccineDoseLine]] = {}
    for line in lines:
        for programme in line.programmes:
            doses_of.setdefault((line.animal_id, programme), []).append(line)
    coverage = {
        (int(task_id), int(animal_id), component)
        for task_id, animal_id, component in (
            await db.execute(
                select(
                    HealthRoundCoverage.task_id,
                    HealthRoundCoverage.animal_id,
                    HealthRoundCoverage.component,
                ).where(
                    HealthRoundCoverage.farm_id == farm_id,
                    HealthRoundCoverage.task_id.in_(sorted({a.task.id for a in anchors.values()})),
                    HealthRoundCoverage.animal_id.in_(animals),
                )
            )
        ).all()
    }
    owed: dict[tuple[int, str], OwedDose] = {}
    for key, anchor in sorted(anchors.items()):
        animal_id, programme = key
        doses = doses_of.get(key, [])
        if (anchor.task.id, animal_id, programme) in coverage:
            continue
        if doses and await _doses_settle_anchor(db, anchor, doses):
            continue
        since = max((line.dose_day for line in doses), default=None)
        chain = [
            source
            for source in found.chain_rows
            if source.animal_id == animal_id
            and source.programme == programme
            and (since is None or source.deferred_on > since)
        ]
        market = sorted(
            {
                (source.deferred_on, source.give_from)
                for source in chain
                if source.reason == DeferralReason.MARKET_READY_FMD.value
                and source.give_from is not None
                and not is_owed_session_round(source.task)
                and found.live(source)
            }
        )
        festivals = {
            date.fromisoformat(str(source.detail["festival"]))
            for source in chain
            if source.reason
            in (DeferralReason.BAKRID_FMD.value, DeferralReason.BAKRID_VACCINE.value)
            and isinstance(source.detail.get("festival"), str)
        }
        owed[key] = OwedDose(
            animal_id=animal_id,
            programme=programme,
            anchor_row_id=anchor.row_id,
            anchor_task_id=anchor.task.id,
            anchor_kind=list_kind_for_task(anchor.task),
            anchor_title_key=anchor.task.title_key,
            reason=anchor.reason,
            deferred_on=anchor.deferred_on,
            give_from=anchor.give_from,
            market_holds=tuple(market),
            festivals=frozenset(festivals),
            chain_since=since,
        )
    return owed


async def _anchor_admits(
    db: AsyncSession, anchor: _Source, late: Sequence[VaccineDoseLine]
) -> bool:
    """An earlier dose entered after the anchor that its list's own
    read-only credit admits as of the anchor's day (R12 settlement (ii)): a
    herd-type round's rule (credited_dose_ids), or for a batch duty any dose
    since the batch's purchase."""
    task = anchor.task
    if task.purchase_batch_id is not None and task.animal_id is None:
        bought = (
            await db.execute(
                select(PurchaseBatch.date).where(
                    PurchaseBatch.id == task.purchase_batch_id,
                    PurchaseBatch.farm_id == task.farm_id,
                )
            )
        ).scalar_one_or_none()
        return bought is not None and any(line.dose_day >= bought for line in late)
    round_ = await db.get(HealthRound, task.id)
    if round_ is None or anchor.programme not in round_.required_components:
        return False
    cohort = await round_cohort_for_task(db, task)
    if not cohort.components:
        return False
    admitted = await credited_dose_ids(
        db,
        cohort,
        round_,
        task.category,
        anchor.programme,
        anchor.deferred_on,
        [line.event_id for line in late],
        counted_as_dose=[line.event_id for line in late],
    )
    return bool(admitted)


# ---------------------------------------------------------------------------
# Owed-dose sessions (D7, R27)
# ---------------------------------------------------------------------------
# The owed round's English title (its taskGen key renders it in the worker's
# language). The longest group with a part fits MAX_TASK_TITLE_LENGTH
# (tests/test_herd_round_deferrals_owed_sessions.py).
OWED_SESSION_TITLE = (
    "Owed {programme} doses ({date}) — listed animals only: each was left out of an "
    "earlier vaccination and is due now; check each goat before dosing"
)
OWED_SESSION_PART_SUFFIX = " (part {part})"


def owed_session_title(components: Sequence[str], session: date, part: int, parts: int) -> str:
    title = OWED_SESSION_TITLE.format(programme=" + ".join(components), date=session.isoformat())
    if parts > 1:
        title += OWED_SESSION_PART_SUFFIX.format(part=part)
    return title[:MAX_TASK_TITLE_LENGTH]


async def precredit_owed_session_coverage(
    db: AsyncSession,
    round_: HealthRound,
    category: str,
    snapshot_day: date,
    *,
    credited_at: datetime,
    animal_ids: Sequence[int] | None = None,
) -> None:
    """Credit an owed round's targets whose owed dose a live dose dated on or
    before ``snapshot_day`` has settled, by the owed rule's one definition
    (RI10): her standing anchor (owed_anchors) settled by the dose
    (dose_settles_anchor: on or after its day, or an earlier dose entered
    late that its list's own credit admits), or, once no anchor stands (her
    source stopped counting, or a person's waiver ended it, after the round
    was issued), a dose on or after the round's session day. The coverage
    points at the real event. At its own snapshot nobody is credited (it
    lists only goats still owed); a dose recorded another way later closes
    her ask (credit_open_rounds)."""
    if category != TaskCategory.VACCINE.value:
        return
    targets_query = select(HealthRoundTarget.animal_id).where(
        HealthRoundTarget.task_id == round_.task_id,
        ~exists().where(
            HealthRoundExclusion.task_id == HealthRoundTarget.task_id,
            HealthRoundExclusion.animal_id == HealthRoundTarget.animal_id,
        ),
    )
    if animal_ids is not None:
        targets_query = targets_query.where(
            HealthRoundTarget.animal_id.in_(sorted(set(animal_ids)))
        )
    targets = [int(animal_id) for animal_id in (await db.execute(targets_query)).scalars()]
    if not targets:
        return
    task = await db.get(Task, round_.task_id)
    session_day = _owed_round_session(task)
    anchors = await owed_anchors(
        db, round_.farm_id, animal_ids=targets, programmes=round_.required_components
    )
    covered = {
        (int(animal_id), component)
        for animal_id, component in (
            await db.execute(
                select(HealthRoundCoverage.animal_id, HealthRoundCoverage.component).where(
                    HealthRoundCoverage.task_id == round_.task_id,
                    HealthRoundCoverage.animal_id.in_(targets),
                )
            )
        ).all()
    }
    values: list[dict[str, Any]] = []
    for line in reversed(await vaccine_dose_lines(db, round_.farm_id, targets, upto=snapshot_day)):
        for component in round_.required_components:
            key = (line.animal_id, component)
            if component not in line.programmes or key in covered:
                continue
            if not await _owed_line_settles(db, anchors.get(key), line, session_day):
                continue
            covered.add(key)
            values.append(
                {
                    "task_id": round_.task_id,
                    "animal_id": line.animal_id,
                    "component": component,
                    "farm_id": round_.farm_id,
                    "health_event_id": line.event_id,
                    "recorded_at": credited_at,
                }
            )
    if values:
        await db.execute(insert(HealthRoundCoverage), values)


def _owed_round_session(task: Task | None) -> date | None:
    """An owed round's session day (its server-owned identity), else its due
    date; None for no task."""
    if task is None:
        return None
    identity = owed_session_of(task.title_args)
    return identity.session if identity is not None else task.due_date


async def _owed_line_settles(
    db: AsyncSession, anchor: _Source | None, line: VaccineDoseLine, session_day: date | None
) -> bool:
    """The owed round's credit rule for one dose line (RI10): her standing
    anchor settled by it, or with none a dose on or after the session."""
    if anchor is not None:
        return await dose_settles_anchor(db, anchor, line)
    return session_day is not None and line.dose_day >= session_day


@dataclass(frozen=True)
class OwedSessionGroup:
    """One owed round to issue: its vaccines and the animals it lists."""

    components: tuple[str, ...]
    animal_ids: tuple[int, ...]


def _group_of(programmes: set[str]) -> list[tuple[str, ...]]:
    """An animal's owed vaccines as owed-round groups: ET and Tetanus in one
    combined vial for an animal owing both, every other one alone."""
    groups: list[tuple[str, ...]] = []
    remaining = set(programmes)
    if set(_ET_TT_GROUP) <= remaining:
        groups.append(_ET_TT_GROUP)
        remaining -= set(_ET_TT_GROUP)
    groups.extend((programme,) for programme in sorted(remaining))
    return groups


async def list_owed_session_candidates(
    db: AsyncSession,
    farm_id: int,
    today: date,
    *,
    group_filter: Callable[[tuple[str, ...]], bool],
    festival: date | None = None,
    festival_only: bool = False,
    lot_of: date | None = None,
) -> list[OwedSessionGroup]:
    """The owed doses listable on ``today`` (a session day, a Bakrid
    catch-up day or a pre-hold FMD day), judged that day with every fact and
    every ask (I9):

    * owed (owed_doses), and on a catch-up day that is no session day only
      the chains a BAKRID row of ``festival`` holds;
    * with ``lot_of`` (a pre-hold FMD day, repair 1, R37): only the FMD
      doses of the males of that Bakrid's lot (their facts' qurbani_lots);
    * no row of the animal and programme dated today (another list deferred
      her today);
    * not deferred by the rule today on an OWED list;
    * not asked elsewhere today: another open round still asking it, a
      pending batch protocol duty, or her own pending vaccine duty giving it
      due before the next session;
    * round-eligible (never a goat in purchase-batch quarantine).

    The facts get this owed map's FMD entries (``fmd_owed``), so the
    clostridial stage's ET judgement sees a Bakrid sale male's owed FMD with
    no second owed_doses call. Grouped per animal (_group_of) and filtered by
    ``group_filter`` (the caller's stage and the worm-check months)."""
    owed = await owed_doses(db, farm_id)
    if not owed:
        return []
    pairs = [
        key
        for key, dose in owed.items()
        if (not festival_only or (festival is not None and festival in dose.festivals))
        and (lot_of is None or key[1] == _FMD)
    ]
    if not pairs:
        return []
    animal_ids = sorted({animal_id for animal_id, _programme in pairs})
    eligible = set(
        (
            await db.execute(
                select(Animal.id).where(
                    round_eligibility_clause(farm_id), Animal.id.in_(animal_ids)
                )
            )
        ).scalars()
    )
    deferred_today = {
        (int(animal_id), programme)
        for animal_id, programme in (
            await db.execute(
                select(VaccineDeferral.animal_id, VaccineDeferral.programme).where(
                    VaccineDeferral.farm_id == farm_id,
                    VaccineDeferral.animal_id.in_(animal_ids),
                    VaccineDeferral.deferred_on == today,
                )
            )
        ).all()
    }
    programmes = sorted({programme for _animal, programme in pairs})
    # RI2: the market holds come from this same owed map (FMD chains only).
    holds = {
        animal_id: dose.market_holds
        for (animal_id, programme), dose in owed.items()
        if programme == _FMD and dose.market_holds
    }
    facts = await load_deferral_facts(
        db,
        farm_id,
        animal_ids,
        [today],
        programmes,
        today=today,
        kind=ListKind.OWED,
        market_holds=holds,
        fmd_owed={
            animal_id: dose for (animal_id, programme), dose in owed.items() if programme == _FMD
        },
    )
    if lot_of is not None:
        pairs = [
            (animal_id, programme)
            for animal_id, programme in pairs
            if animal_id in facts and lot_of in facts[animal_id].qurbani_lots
        ]
        if not pairs:
            return []
    next_session = next_vaccination_session(today + timedelta(days=1))
    own_duties: dict[int, set[str]] = {}
    for animal_id, title, category in (
        await db.execute(
            select(Task.animal_id, Task.title, Task.category).where(
                Task.farm_id == farm_id,
                Task.animal_id.in_(animal_ids),
                Task.status == TaskStatus.PENDING.value,
                Task.category == TaskCategory.VACCINE.value,
                Task.due_date < next_session,
            )
        )
    ).all():
        if animal_id is not None:
            own_duties.setdefault(int(animal_id), set()).update(
                programmes_given_by_task(title, category)
            )
    asked: dict[str, set[int]] = {}
    for programme in programmes:
        ids = [animal_id for animal_id, owed_programme in pairs if owed_programme == programme]
        elsewhere = set(
            (
                await db.execute(
                    select(Animal.id).where(
                        Animal.farm_id == farm_id,
                        Animal.id.in_(ids),
                        owed_by_another_round_clause(
                            programme, exclude_task_id=None, young_stock_only=False, since=None
                        ),
                    )
                )
            ).scalars()
        )
        elsewhere |= await owed_by_batch_protocol_ids(db, farm_id, programme, ids, today)
        asked[programme] = elsewhere
    listable: dict[int, set[str]] = {}
    for animal_id, programme in pairs:
        if animal_id not in eligible or (animal_id, programme) in deferred_today:
            continue
        if animal_id in asked.get(programme, set()):
            continue
        if programme in own_duties.get(animal_id, set()):
            continue
        animal_facts = facts.get(animal_id)
        if animal_facts is None:
            continue
        if deferral_for(animal_facts, programme, today, ListKind.OWED, round_due=today) is not None:
            continue
        listable.setdefault(animal_id, set()).add(programme)
    grouped: dict[tuple[str, ...], list[int]] = {}
    for animal_id, owed_programmes in sorted(listable.items()):
        for group in _group_of(owed_programmes):
            if group_filter(group):
                grouped.setdefault(group, []).append(animal_id)
    return [
        OwedSessionGroup(components, tuple(sorted(ids)))
        for components, ids in sorted(grouped.items())
    ]


# ---------------------------------------------------------------------------
# 'Not fit today' marks and the vet's review (D8, R8, R9, R29)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class FitnessMarkResult:
    marks: list[VaccineFitnessMark]
    deferred_rows: int
    completed: bool
    vet_review_task_ids: list[int]
    killed_vaccines_wait: bool


# The vet review's English title (taskGen.vaccine_fitness_vet_review).
VET_REVIEW_TITLE = (
    "Vet: examine {tag} — failed the vaccination fitness check {count} times ({programmes}); "
    "record a deworming or treatment from this duty, or keep her waiting"
)
VET_REVIEW_TAG_MAX = 50
_DRENCH_SIGNS: frozenset[str] = frozenset({"FAMACHA_4_5", "BOTTLE_JAW", "BCS_UNDER_2"})


def vet_review_title(tag: str, count: int, programmes: Sequence[str]) -> str:
    title = VET_REVIEW_TITLE.format(
        tag=tag[:VET_REVIEW_TAG_MAX], count=count, programmes=", ".join(programmes)
    )
    return title[:MAX_TASK_TITLE_LENGTH]


def vet_review_record_type(signs: Sequence[str]) -> str:
    """The record the vet review's link opens: a drench when the streak's
    signs are only FAMACHA 4-5, bottle jaw or thinness, else a treatment."""
    return (
        HealthEventType.DEWORMING.value
        if signs and set(signs) <= _DRENCH_SIGNS
        else HealthEventType.TREATMENT.value
    )


async def list_programmes_for_marks(db: AsyncSession, task: Task | None) -> tuple[str, ...]:
    """The vaccines a marked list asks: a round's components, a batch duty's
    programmes, her own duty's programmes, none for a mark with no duty."""
    if task is None:
        return ()
    if is_herd_round(task):
        round_ = await db.get(HealthRound, task.id)
        return tuple(round_.required_components) if round_ is not None else ()
    if task.purchase_batch_id is not None and task.animal_id is None:
        return batch_deferral_programmes(task)
    return tuple(programmes_given_by_task(task.title, task.category))


async def add_fitness_marks(
    db: AsyncSession,
    *,
    farm: Farm,
    task: Task | None,
    animal_ids: Sequence[int],
    signs: Sequence[str],
    temperature_c: float | None,
    note: str | None,
    user: User,
    day: date,
) -> FitnessMarkResult:
    """Store one mark per animal (an identical mark by the same recorder that
    day is a replay and a no-op), write the rule's rows for a round's or a
    batch duty's units the signs stop, and add the vet's review at a
    streak's second failure (R8, R9). The caller holds the queue mutex, the
    animals' locks and the task's."""
    sign_set = sorted(set(signs))
    marks: list[VaccineFitnessMark] = []
    for animal_id in sorted(set(animal_ids)):
        existing = (
            (
                await db.execute(
                    select(VaccineFitnessMark).where(
                        VaccineFitnessMark.farm_id == farm.id,
                        VaccineFitnessMark.animal_id == animal_id,
                        VaccineFitnessMark.marked_on == day,
                        VaccineFitnessMark.recorded_by_id == user.id,
                        VaccineFitnessMark.voided_at.is_(None),
                        (
                            VaccineFitnessMark.task_id.is_(None)
                            if task is None
                            else VaccineFitnessMark.task_id == task.id
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
        replay = next(
            (
                mark
                for mark in existing
                if sorted(mark.signs) == sign_set
                and (mark.note or None) == (note or None)
                and (
                    (mark.temperature_c is None and temperature_c is None)
                    or (
                        mark.temperature_c is not None
                        and temperature_c is not None
                        and float(mark.temperature_c) == float(temperature_c)
                    )
                )
            ),
            None,
        )
        if replay is not None:
            marks.append(replay)
            continue
        mark = VaccineFitnessMark(
            farm_id=farm.id,
            task_id=task.id if task is not None else None,
            animal_id=animal_id,
            marked_on=day,
            signs=sign_set,
            temperature_c=temperature_c,
            note=note or None,
            recorded_by_id=user.id,
        )
        db.add(mark)
        marks.append(mark)
    await db.flush()
    written = 0
    completed = False
    if task is not None and task.category == TaskCategory.VACCINE.value:
        if is_herd_round(task):
            round_ = await db.get(HealthRound, task.id)
            if round_ is not None:
                written = await apply_round_deferrals(
                    db, task, round_, day, today=day, animal_ids=animal_ids
                )
                completed = written > 0 and await round_is_complete(db, round_)
        elif task.purchase_batch_id is not None and task.animal_id is None:
            deferred = await batch_duty_deferrals(db, task, animal_ids, day, today=day)
            written = await apply_batch_deferrals(
                db,
                task,
                {
                    animal_id: [
                        (programme, deferral)
                        for programme, deferral in items
                        if deferral.reason == DeferralReason.FITNESS
                    ]
                    for animal_id, items in deferred.items()
                },
                day,
            )
    listed = await list_programmes_for_marks(db, task)
    # Whether a killed vaccine (FMD, ET, ET + TT...) waits for these signs:
    # only a fever or illness stops one (Q17 decision 6).
    killed_wait = bool(set(sign_set) & vaccine_deferrals.FEVER_OR_ILLNESS)
    reviews = await add_fitness_vet_reviews(
        db, farm=farm, animal_ids=animal_ids, listed=listed, day=day
    )
    return FitnessMarkResult(marks, written, completed, reviews, killed_wait)


async def fitness_vet_review_streak(
    db: AsyncSession, farm_id: int, animal_id: int, programmes: Sequence[str]
) -> tuple[date | None, int, list[str], list[str]]:
    """(streak start, mark days, programmes, signs) of the goat's current
    fitness streak (R9): for each programme she owes, or the marked list
    asks of her, her non-voided mark days after her last live dose of it,
    counting only marks whose signs stop it. The streak is the programmes
    whose count reached FITNESS_MAX_RECHECKS; its start the earliest counted
    day among them."""
    owed = await owed_doses(db, farm_id, animal_ids=[animal_id])
    names = sorted({*programmes, *(programme for _animal, programme in owed)})
    if not names:
        return None, 0, [], []
    lines = await vaccine_dose_lines(db, farm_id, [animal_id])
    marks = (
        await db.execute(
            select(VaccineFitnessMark.marked_on, VaccineFitnessMark.signs).where(
                VaccineFitnessMark.farm_id == farm_id,
                VaccineFitnessMark.animal_id == animal_id,
                VaccineFitnessMark.voided_at.is_(None),
            )
        )
    ).all()
    start: date | None = None
    count = 0
    streak: list[str] = []
    signs: set[str] = set()
    for name in names:
        last = max((line.dose_day for line in lines if name in line.programmes), default=None)
        counted = sorted(
            {
                marked_on
                for marked_on, mark_signs in marks
                if (last is None or marked_on > last)
                and fitness_defers(name, frozenset(mark_signs))
            }
        )
        if len(counted) >= vaccine_deferrals.FITNESS_MAX_RECHECKS:
            streak.append(name)
            start = counted[0] if start is None else min(start, counted[0])
            count = max(count, len(counted))
            for marked_on, mark_signs in marks:
                if marked_on in counted:
                    signs.update(
                        vaccine_deferrals.fitness_stopping_signs(name, frozenset(mark_signs))
                    )
    return start, count, streak, sorted(signs)


async def add_fitness_vet_reviews(
    db: AsyncSession,
    *,
    farm: Farm,
    animal_ids: Sequence[int],
    listed: Sequence[str],
    day: date,
) -> list[int]:
    """One vaccine_fitness_vet_review HEALTH_CHECK duty per streak (R9),
    routed to the VET role, on the goat (never a batch link: _add_task)."""
    created: list[int] = []
    for animal_id in sorted(set(animal_ids)):
        start, count, programmes, signs = await fitness_vet_review_streak(
            db, farm.id, animal_id, listed
        )
        if start is None or not programmes:
            continue
        exists_already = (
            await db.execute(
                select(Task.id)
                .where(
                    Task.farm_id == farm.id,
                    Task.animal_id == animal_id,
                    Task.title_key == VACCINE_FITNESS_VET_REVIEW_KEY,
                    Task.title_args["since"].as_string() == start.isoformat(),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if exists_already is not None:
            continue
        animal = await db.get(Animal, animal_id)
        if animal is None:
            continue
        tag = animal.tag_number[:VET_REVIEW_TAG_MAX]
        task = await _add_task(
            db,
            farm.id,
            vet_review_title(tag, count, programmes),
            day,
            TaskCategory.HEALTH_CHECK,
            animal_id=animal_id,
            title_key=VACCINE_FITNESS_VET_REVIEW_KEY,
            title_args={
                "tag": tag,
                "count": count,
                "programmes": programmes,
                "signs": signs,
                "since": start.isoformat(),
                "due_date": day.isoformat(),
            },
        )
        await db.flush()
        created.append(task.id)
    return created


class FitnessMarkAlreadyVoided(Exception):
    """The mark was voided before (R29: once only)."""


class FitnessMarkVoidForbidden(Exception):
    """Neither the farm owner nor the mark's recorder on its farm day."""


def may_void_fitness_mark(mark: VaccineFitnessMark, *, farm: Farm, user: User, today: date) -> bool:
    """Whether ``user`` may void ``mark`` now (R29; the one predicate the void
    route and every response's can_void use): the mark is not voided, and
    the user is the farm owner (any day) or the mark's recorder on the farm
    day it was recorded (hfu-09's rule). The caller checks health.manage."""
    if mark.voided_at is not None:
        return False
    if farm.owner_id == user.id:
        return True
    same_day = business_date(mark.recorded_at, farm.timezone) == today
    return mark.recorded_by_id == user.id and same_day


async def open_fitness_marks(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], *, today: date
) -> list[VaccineFitnessMark]:
    """The farm's non-voided marks of these animals from the last
    FITNESS_RECHECK_MIN_DAYS days (the longest any mark defers), newest
    first (R29's reach: every surface's panel lists them to void)."""
    ids = sorted(set(animal_ids))
    if not ids:
        return []
    since = today - timedelta(days=vaccine_deferrals.FITNESS_RECHECK_MIN_DAYS - 1)
    return list(
        (
            await db.execute(
                select(VaccineFitnessMark)
                .where(
                    VaccineFitnessMark.farm_id == farm_id,
                    VaccineFitnessMark.animal_id.in_(ids),
                    VaccineFitnessMark.voided_at.is_(None),
                    VaccineFitnessMark.marked_on >= since,
                )
                .order_by(VaccineFitnessMark.marked_on.desc(), VaccineFitnessMark.id.desc())
            )
        ).scalars()
    )


async def void_fitness_mark(
    db: AsyncSession, mark: VaccineFitnessMark, *, farm: Farm, user: User, reason: str, today: date
) -> None:
    """Void a mark once (R29): the owner on any day, its recorder on the farm
    day it was recorded (hfu-09's rule). Rows already written from it stay;
    those doses are judged again at the next session. Raises
    FitnessMarkAlreadyVoided or FitnessMarkVoidForbidden (the route's 409 and
    403)."""
    if mark.voided_at is not None:
        raise FitnessMarkAlreadyVoided
    if not may_void_fitness_mark(mark, farm=farm, user=user, today=today):
        raise FitnessMarkVoidForbidden
    mark.voided_at = utcnow()
    mark.voided_by_id = user.id
    mark.void_reason = reason
    await db.flush()
