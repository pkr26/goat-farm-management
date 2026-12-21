"""Declared herd cohorts and per-animal, per-component treatment evidence.

The caller locks the task before changing a round. Existing completed tasks
are never backfilled: their historical scope cannot be reconstructed honestly.

Who a herd round targets (health-02): every ACTIVE animal except a purchase
batch's animals still in QUARANTINE. Those follow their batch's 45-day
protocol (day-4 deworming, day-10 PPR, day-20 ET+TT, day-30 Goat Pox, day-40
FMD), and its release refuses to run until those duties are done; claiming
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
batch's animals. Without it a batch that sat out the 1 May ET + HS round
(or a CCPP round the farm declared itself: the cadence has had none since
cadence-jan27) waited a year for the dose. An open whole-herd round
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
  (FMD, PPR and Goat Pox at 4 months; ET at 2), which the course doses at
  that age, and a programme outside the course by its own template age (HS
  at 4 months, so the ET + HS round is gated at 4; deworming at 2, so the
  June deworming round, worked as a check, lists goats from 2 months; a CCPP
  round the farm declares itself at its label's age). Before health-07 a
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

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from types import MappingProxyType
from typing import Any, Literal

from sqlalchemy import (
    Date,
    Integer,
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
    tuple_,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    MAX_BATCH_COUNT,
    QUARANTINE_PROTOCOL,
    Animal,
    AnimalStatus,
    Bucket,
    Farm,
    HealthEvent,
    HealthEventType,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    PrecreditRule,
    PurchaseBatch,
    Task,
    TaskCategory,
    TaskStatus,
    User,
    VaccineTemplate,
    live_health_event,
)
from ..utils import add_months, business_date, today, utcnow
from ._common import _add_task
from .breeding import open_pregnancy_days
from .health import (
    ET_REPEAT_WINDOW_DAYS,
    ET_TEMPLATE,
    PRE_KIDDING_ET_TEMPLATE,
    PRE_KIDDING_VACCINE_TITLE,
    QUARANTINE_CATCH_UP_ROUND_KEY,
    VOID_CATCH_UP_ROUND_KEY,
    YOUNG_STOCK_ROUND_KEYS,
    ProgrammeEvidence,
    ProgrammeSpec,
    _booster_interval,
    dose_template_names,
    et_dam_protection,
    is_quarantine_catch_up_round,
    is_void_catch_up_round,
    is_young_stock_round,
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
)
from .herd_series import next_whole_herd_round_date
from .vaccine_course import BOOSTER_COUNT_MIN_DAYS
from .vaccine_course import LIVE_VACCINE_PROGRAMMES as LIVE_VACCINE_PROGRAMMES
from .young_stock import (
    CourseProgramme,
    YoungStockRound,
    below_first_dose_age,
    course_credited_dose_ids,
    load_course,
    next_month_round_takes,
    precredit_course_coverage,
    step_member_clause,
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
# Maternal PPR antibody can be detectable up to 6 months (Balamurugan 2012,
# ICAR-IVRI): a PPR or Goat Pox dose given younger than this is credited only
# while the animal is younger than JUVENILE_CREDIT_MAX_AGE_MONTHS, so the
# animal's first whole-herd round from that age gives it a second dose.
JUVENILE_DOSE_MAX_AGE_MONTHS = 6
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
DEWORM_GAP_PROGRAMMES: tuple[str, ...] = (
    "PPR",
    "Goat Pox",
    "FMD",
    "Haemorrhagic Septicaemia (HS)",
    "CCPP",
)
# A record of any type whose product names a macrocyclic lactone counts as a
# drench for the spacing (a mange injection, a pour-on), as every DEWORMING
# record does.
MACROCYCLIC_LACTONE_NAMES: tuple[str, ...] = ("ivermectin", "doramectin", "moxidectin")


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
    *, vet: date, first: date, reaches: bool, day: date, threshold: date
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

    The seam: dated-repeats-and-young-stock-guards, with its round that asks
    on the date, relaxes the floor to ``day`` plus the tolerance and a day
    for FMD and ET completed courses only; PPR and Goat Pox keep the reach on
    the date.
    """
    tolerance = timedelta(days=PRECREDIT_REACH_TOLERANCE_DAYS)
    if vet >= dated_repeat_floor(day, threshold):
        return True
    return reaches and first >= day - tolerance and vet > day + tolerance


def herd_window_credit(
    template: ProgrammeSpec,
    evidence: ProgrammeEvidence | None,
    day: date,
    *,
    dob: date | None = None,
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
    vet = next((dose.next_due_date for dose in reversed(group) if dose.next_due_date), None)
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
        credited = dated_repeat_credited(
            vet=vet, first=first.event_date, reaches=reaches, day=day, threshold=threshold
        )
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
    credited = herd_window_credit(template, evidence, anchor, dob=dob)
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
OWING_ROUND_HORIZON_MONTHS = 1

# Why a herd round cannot be declared: nobody its rule admits is on the farm
# today. Byte-pinned by the client (server-error-phrases.ts), which shows the
# round panel's own nothing-to-start sentence in the worker's language.
ROUND_HAS_NO_MEMBERS_DETAIL = (
    "No active animal outside batch quarantine can join this round; "
    "batch quarantine animals follow their quarantine protocol, and kids "
    "below a course programme's first-dose age follow the young-stock course"
)


def owing_round_horizon(snapshot_day: date) -> date:
    """The earliest due date of a young-stock round a whole-herd round defers to."""
    return add_months(snapshot_day.replace(day=1), -OWING_ROUND_HORIZON_MONTHS)


def is_herd_round(task: Task) -> bool:
    return (
        task.category in ("VACCINE", "DEWORMING")
        and task.animal_id is None
        and task.purchase_batch_id is None
    )


# Programmes a purchase batch's 45-day protocol gives (models/helpers
# _QUARANTINE_PROTOCOL), read as each duty's dose is recorded and given
# (programmes_given_by_task, hfu-09): Deworming, PPR, ET and Tetanus (the
# day-20 ET + Tetanus vial gives both), Goat Pox and FMD as seeded. A released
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

# Herd rounds a batch's release never joins or catches up: the young-stock
# course (next month's round takes released stock by the course's own rule)
# and the catch-up rounds themselves (each lists its own animals only: one
# batch's, or those a voided health record left owing a dose, hfu-09).
_RELEASE_IGNORES_ROUND_KEYS: frozenset[str] = YOUNG_STOCK_ROUND_KEYS | {
    QUARANTINE_CATCH_UP_ROUND_KEY,
    VOID_CATCH_UP_ROUND_KEY,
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


def _round_still_asks(
    component: str,
    target: type[HealthRoundTarget],
    round_: type[HealthRound],
    task: type[Task],
) -> list[ColumnElement[bool]]:
    """``target``'s round is a PENDING, snapshotted herd-level round that has
    not excluded its animal, declares ``component`` and holds no coverage of
    it for the animal yet: it still asks the animal for that dose."""
    return [
        *_open_round_declares(component, target, round_, task),
        ~exists().where(
            HealthRoundExclusion.task_id == target.task_id,
            HealthRoundExclusion.animal_id == target.animal_id,
        ),
        ~exists().where(
            HealthRoundCoverage.task_id == target.task_id,
            HealthRoundCoverage.animal_id == target.animal_id,
            HealthRoundCoverage.component == component,
        ),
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


def excluded_by_open_round_clause(component: str) -> ColumnElement[bool]:
    """An open round that declares ``component`` has excluded the animal (hfu-09).

    A PENDING, snapshotted herd-level round lists the animal as a target,
    declares the component and holds an exclusion of the animal (with its
    reason: often the vet's "wait" for a late-pregnant, sick or weak goat).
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
        exists().where(
            HealthRoundExclusion.task_id == target.task_id,
            HealthRoundExclusion.animal_id == target.animal_id,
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
    component (programmes_given_by_task: the day-20 ET + Tetanus duty gives
    ET and TT), unless hfu-17 leaves her out of that duty: a single-programme
    duty leaves out the animals that already had its vaccine since arrival
    (batch_duty_doses, read as the duty's review reads it on
    ``business_day``). The day-20 ET + Tetanus duty keeps everyone listed.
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
    duties = await db.execute(
        select(Task.purchase_batch_id, Task.title, Task.category)
        .where(
            Task.farm_id == farm_id,
            Task.purchase_batch_id.in_(sorted(batches)),
            Task.animal_id.is_(None),
            Task.status == TaskStatus.PENDING.value,
            Task.category.in_((TaskCategory.VACCINE.value, TaskCategory.DEWORMING.value)),
        )
        .order_by(Task.purchase_batch_id, Task.id)
    )
    owed: set[int] = set()
    for batch_id, title, category in duties.all():
        if component not in programmes_given_by_task(title, category):
            continue
        listed = batches[int(batch_id)]
        templates, combined = batch_duty_programmes(title, category)
        left_out: set[int] = set()
        if templates and not combined:
            left_out = {
                dose.animal_id
                for dose in await batch_duty_doses(
                    db,
                    farm_id=farm_id,
                    purchase_batch_id=int(batch_id),
                    templates=templates,
                    review_day=business_day,
                    animal_ids=listed,
                )
            }
        owed.update(animal_id for animal_id in listed if animal_id not in left_out)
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
    product also gives tetanus (the day-20 ET + Tetanus duty).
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
                # Still lacking here: not excluded, not yet covered.
                ~exists().where(
                    HealthRoundExclusion.task_id == round_.task_id,
                    HealthRoundExclusion.animal_id == target.animal_id,
                ),
                ~exists().where(
                    HealthRoundCoverage.task_id == round_.task_id,
                    HealthRoundCoverage.animal_id == target.animal_id,
                    HealthRoundCoverage.component == component,
                ),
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
    the day-4 deworming, day-10 PPR, day-20 ET + Tetanus, day-30 Goat Pox and
    day-40 FMD duties are recorded for the batch's ACTIVE QUARANTINE set.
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
    covered_here = (
        select(func.array_agg(HealthRoundCoverage.component))
        .where(
            HealthRoundCoverage.task_id == round_.task_id,
            HealthRoundCoverage.animal_id == HealthRoundTarget.animal_id,
        )
        .correlate(HealthRoundTarget)
        .scalar_subquery()
    )
    rows = await db.execute(
        select(
            HealthRoundTarget.animal_id,
            covered_here,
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
    for (
        animal_id,
        covered,
        task_id,
        title_key,
        title_args,
        title,
        category,
        due_date,
    ) in rows.all():
        lacking = set(wanted) - set(covered or ())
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
    whether its product also gives tetanus (the day-20 ET + Tetanus duty)."""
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
    (batch_duty_doses): the duty's own, and for the day-20 ET + Tetanus duty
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
# second drench drug in its place. The medicine register (a later cluster)
# adds the farm rule: no albendazole for any female 6 months or older.
NO_ALBENDAZOLE_BEFORE_GESTATION_DAY = 45
# A female this old in BREEDING may be in kid (MSD: puberty in does at 6-8
# months).
NO_ALBENDAZOLE_BREEDING_FEMALE_MIN_AGE_MONTHS = 6
# The quarantine protocol's live vaccines (day-10 PPR, day-30 Goat Pox,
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


def pregnancy_note_kinds(
    programmes: Sequence[str], *, batch_duty: bool
) -> frozenset[PregnancyNoteKind]:
    """The marks a dosing list of these programmes carries (health-fu-03).

    NO_BENZIMIDAZOLE (no albendazole) on any deworming list (the
    quarantine's day-4 duty and every herd deworming round); LIVE_VACCINE on
    a purchase batch's protocol duties only (its day-10 PPR and day-30 Goat
    Pox); PRE_KIDDING_ET on any list giving ET: the batch's day-20 ET +
    Tetanus, and a herd round's ET (the May ET + HS round, an ET booster
    round), which can come days before a doe's pre-kidding ET + TT.
    """
    kinds: set[PregnancyNoteKind] = set()
    if "Deworming" in programmes:
        kinds.add("NO_BENZIMIDAZOLE")
    if batch_duty and LIVE_VACCINE_PROGRAMMES.intersection(programmes):
        kinds.add("LIVE_VACCINE")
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
    # round is gated by age (HS in the ET + HS round; health-07: deworming in
    # the deworming round, gated by its own age). The kids it leaves out for
    # their age get the course programmes from the kids' rounds, and these
    # not before the round's next cycle (or, for a round with no course
    # programme, once they are old enough for it).
    young_stock_gap: tuple[str, ...] = ()
    # health-08-worm-checks: the pens a worm check lists (WORM_CHECK_PENS:
    # the pre-kidding check's five, the kid-pen count's two), as they stand on
    # the day the rule is applied; empty for every other round (every pen).
    buckets: tuple[str, ...] = ()

    def in_pens_clause(self) -> ColumnElement[bool] | None:
        """The animal stands in one of the round's pens, or None for a round
        of every pen."""
        return Animal.current_bucket.in_(list(self.buckets)) if self.buckets else None

    def member_clause(self, snapshot_day: date, *, task_id: int | None) -> ColumnElement[bool]:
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
                            next_month_round_takes(programme, step.kind, snapshot_day),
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
                                next_month_round_takes(programme, "first_dose", snapshot_day),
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
                                next_month_round_takes(programme, "booster", snapshot_day),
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
            or not self.components
        ):
            return None
        if not (self.min_age_months or self.course_programmes):
            return None
        conditions: list[ColumnElement[bool]] = [round_eligibility_clause(self.farm_id)]
        in_pens = self.in_pens_clause()
        if in_pens is not None:
            conditions.append(in_pens)
        conditions.append(~self.member_clause(snapshot_day, task_id=task_id))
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
    # The course programmes this cohort reads doses of, with the farm's early
    # courses loaded (young_stock.with_early_courses, hfu-08 verification
    # round 1): the course counts a dose below the valid window exactly when
    # the animal's schedule page does.
    course = await with_early_courses(db, task.farm_id, await load_course(db), names=components)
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
    return RoundCohort(
        task.farm_id,
        components,
        None,
        min_age or None,
        course_programmes,
        young_stock_gap=gap,
        buckets=buckets,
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
    if cohort.young_stock is not None:
        await precredit_course_coverage(
            db,
            round_,
            cohort.young_stock.step,
            snapshot_day,
            category=category,
            credited_at=credited_at,
            animal_ids=animal_ids,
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
    for programme in programmes:
        conditions = _recent_dose_conditions(programme, category, round_.farm_id, snapshot_day)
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


def _recent_dose_conditions(
    programme: HerdCreditProgramme,
    category: str,
    farm_id: int,
    snapshot_day: date,
    *,
    counted_as_dose: Sequence[int] = (),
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
    linkage (_dose_of_template).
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
    dated_repeat = and_(
        vet_date.is_not(None),
        or_(
            and_(juvenile_dose, reaches, vet_date > snapshot_day),
            and_(
                ~juvenile_dose,
                or_(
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
    completed_course_credit = or_(dated_repeat, and_(vet_date.is_(None), reaches))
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
    conditions = _recent_dose_conditions(
        programme, category, round_.farm_id, snapshot_day, counted_as_dose=counted_as_dose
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
    standing: dict[int, tuple[bool, int | None]] = {}
    for animal_id in ids:
        found = evidence.get(animal_id, {}).get(template.id)
        row = schedule_standing(
            template, found, dobs.get(animal_id), day, dam_et_protected=dams.get(animal_id)
        )
        owed = owes_on_schedule(row, day)
        if not owed and rule == "herd":
            owed = (
                anchor is None
                or herd_anchor_credit(template, found, anchor, dob=dobs.get(animal_id)) is None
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
            ~exists().where(
                HealthRoundCoverage.task_id == HealthRoundTarget.task_id,
                HealthRoundCoverage.animal_id == HealthRoundTarget.animal_id,
                HealthRoundCoverage.component == component,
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
    """Reject unsnapshotted/excluded members and already recorded components."""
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
    and the ET + HS round both listing a kid), per animal at a department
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


async def round_counts(db: AsyncSession, round_: HealthRound) -> tuple[int, int, int, int]:
    """Return total members, exclusions, covered members and remaining units."""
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
    eligible_coverage = (
        select(HealthRoundCoverage.animal_id, func.count().label("units"))
        .where(
            HealthRoundCoverage.task_id == round_.task_id,
            HealthRoundCoverage.component.in_(round_.required_components),
            ~exists().where(
                HealthRoundExclusion.task_id == HealthRoundCoverage.task_id,
                HealthRoundExclusion.animal_id == HealthRoundCoverage.animal_id,
            ),
        )
        .group_by(HealthRoundCoverage.animal_id)
        .subquery()
    )
    covered, units = (
        await db.execute(
            select(
                func.count().filter(eligible_coverage.c.units == len(round_.required_components)),
                func.coalesce(func.sum(eligible_coverage.c.units), 0),
            )
        )
    ).one()
    remaining = (total - excluded) * len(round_.required_components) - int(units)
    return total, excluded, covered, remaining


async def round_is_complete(db: AsyncSession, round_: HealthRound) -> bool:
    total, _excluded, _covered, remaining = await round_counts(db, round_)
    # An empty farm is no evidence of a completed treatment round.
    return total > 0 and remaining == 0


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
        recorded = set(
            (
                await db.execute(
                    select(HealthRoundCoverage.component).where(
                        HealthRoundCoverage.task_id == task.id,
                        HealthRoundCoverage.animal_id == animal_id,
                    )
                )
            ).scalars()
        )
        if recorded.issuperset(round_.required_components):
            continue
        db.add(
            HealthRoundExclusion(
                farm_id=farm_id,
                task_id=task.id,
                animal_id=animal_id,
                reason=reason,
                recorded_by_id=user.id,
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
      year's ET + HS round still PENDING) leaves the component owed all the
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
    arrival = (
        await db.execute(
            select(PurchaseBatch.date).where(
                PurchaseBatch.id == batch_id, PurchaseBatch.farm_id == farm_id
            )
        )
    ).scalar_one_or_none()
    farm = await db.get(Farm, farm_id)
    if arrival is None or farm is None or arrival > release_day:
        return None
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
        missing = [
            name
            for name in round_.required_components
            if name not in QUARANTINE_PROTOCOL_PROGRAMMES
        ]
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
    # months, and the ET + HS round, at HS's 4) take the oldest gate, as one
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


def is_drench_product(product_name: str | None) -> bool:
    """A product that names a macrocyclic lactone (an ivermectin injection, a
    doramectin pour-on): a drench for the spacing whatever the record's type."""
    text = (product_name or "").lower()
    return any(name in text for name in MACROCYCLIC_LACTONE_NAMES)


def drench_record_clause() -> ColumnElement[bool]:
    """SQL twin of what counts as a drench for the spacing: every live
    DEWORMING record, and a live record of any type whose product names a
    macrocyclic lactone (is_drench_product). hfu-09: a voided record gave
    nothing."""
    product = func.lower(func.coalesce(HealthEvent.product_name, ""))
    return and_(
        live_health_event(),
        or_(
            HealthEvent.type == HealthEventType.DEWORMING.value,
            *(product.contains(name, autoescape=True) for name in MACROCYCLIC_LACTONE_NAMES),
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
