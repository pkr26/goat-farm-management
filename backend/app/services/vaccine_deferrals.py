"""One deferral rule for every vaccine list (herd-round-deferrals-and-spacing).

The owner's research register of 18 December 2026 (Q17, CAL-GOAT-POX,
CAL-FMD, CAL-BAKRID, Q2, Q14, H06-PARTIAL) and the principles audit of 22
December 2026 (pa-01 parts 1-2, pa-23 part 4) decide which goats a vaccine
list leaves out on a day, and when each one is owed her dose. This module
holds that decision as one pure function, ``deferral_for``, over an ordered
table, ``DEFERRAL_RULES``. It reads no database: the facts loader
(services/health_rounds.load_deferral_facts) builds a ``DeferralFacts`` per
goat, and every vaccine surface asks this rule, so the herd rounds, the
kids' and booster rounds, the owed-dose rounds, the purchase-batch protocol
duties, a goat's own vaccine duties and the unlinked records all agree.

The rules, first match wins (``deferral_for``):

1. DISEASE_HOLD (pa-01): a goat under an open disease hold gets no vaccine
   on any list. Owed from the first session on or after the clearance. A
   ward hold (quarantine-v2, round C) holds a goat only on days she is in
   QUARANTINE.
2. QUIET_PERIOD (Q2, Q14, H06-PARTIAL): no vaccine from EKD-13 through
   kidding + 13 (EKD-14 and kidding + 14 are dosing days), nor from an
   abortion through loss + 13, nor for a doe in the kidding pen who has not
   kidded there. Every list but a triggered one (the tetanus after a hard
   kidding, herd-vaccines-02's). An open service with no kidding or loss
   recorded is quiet through EKD + 18, her latest planned kidding plus 13
   (dated-repeats-and-young-stock-guards, owner research follow-up R27:
   young_stock.KIDDING_LATEST_AFTER_EKD_DAYS), and owed from EKD + 19.
3. BAKRID_FMD and 4. BAKRID_VACCINE (CAL-BAKRID): the Qurbani lot gets no
   FMD (nor an unnamed vaccine) from Bakrid - 60, and no other vaccine from
   Bakrid - 28, through Bakrid + 6; the held doses are owed on the catch-up
   day, Bakrid + 7 (services/bakrid_guard). On a purchase batch's list
   (quarantine-v2, R26) only when the batch's release day (its day 45) is on
   or before Bakrid + 6: a batch still in quarantine after the festival is
   sold at none of it.
5. MARKET_READY_FMD (CAL-FMD, CAL-BAKRID E): a male in the sale stream (a
   male, not kept as a sire, in MALE_KIDS, with no withdrawal that rules out
   a sale within 60 days) gets no FMD on the herd, kids', booster and owed
   lists for 60 days after the first list since his last FMD dose that left
   him out (``market_holds``, one hold per FMD chain, read as of the day
   judged): every market list doses him from that day. With no such list a
   herd, kids' or booster list starts the hold on a day he meets the
   register's four conditions (MALE_KIDS, 8 months or older, 24 kg or more,
   not kept as a sire: dashboard.fmd_sale_stock_clause), and an owed list
   holds him until 60 days after he first became market-ready in his current
   MALE_KIDS stay. A weigh-in under 24 kg or a short withdrawal never ends a
   hold. A male of the lot the festival hold keeps that day (``lot_festival``,
   the one test FMD-first reads too) is the Bakrid guard's, never held here.
6. PPR_LATE_PREGNANCY (Q17, Q14): no PPR from gestation day 90, nor (round B,
   repairs 4 and 5) for a doe the vet marked visibly late pregnant at her
   arrival check, whatever stage the seller gave, until an open scan, a kidding
   or a loss since, a stage the vet or a scan gave, or the vet's cleared look
   ends it (``LatePregnantLook``, services/quarantine_pregnancy): the dose is
   then owed.
7. PPR_POSSIBLE_PREGNANCY (Q17): a doe with an adult PPR dose gets none
   while she may be in kid.
8. LIVE_VACCINE_POSSIBLE_PREGNANCY (CAL-GOAT-POX): no goat pox or anthrax
   (nor an unnamed vaccine) while she may be in kid.
9. PPR_PREGNANCY_DAY_UNKNOWN (Q17 decision 5): a doe with no adult PPR dose
   who may be in kid with no recorded service gets none on the herd-type
   lists (her gestation day is unknown); batch and outbreak lists dose her.
10. EARLY_PREGNANCY (pregnancy programme 'Service to day 41'): no vaccine
    from a herd-type list in the first 41 days after a service.
11. FMD_CLOSTRIDIAL_SPACING (CAL-FMD (3)): FMD waits 7 days after an ET,
    ET + TT, tetanus or Black Quarter dose, or one listed for her. On the
    kids' and booster lists (dated-repeats-and-young-stock-guards, register
    Q6: 'a kid listed for an ET step in a month gets its FMD the next
    month') a clostridial dose given that month, or one listed for her,
    holds FMD to the next month's kids' FMD round day
    (young_stock.kids_fmd_round_day), once per due dose: when her FMD is
    already owed from such a hold on an earlier kids' or booster list, the
    7-day spacing applies, so FMD is never pushed month after month. For a
    Bakrid sale male (repair 1, owner research item R37) the order turns
    round only in the week before his 60 days without FMD (``fmd_first_from``
    to Bakrid - 61): his FMD stops waiting for an ask whose dose day falls in
    it (``clostridial_first_reaches``), his ET, ET + TT, tetanus or Black
    Quarter dose waits 7 days after his FMD dose or after the day his FMD is
    still due and possible before the hold (``fmd_first_holds``,
    ``fmd_feasible_from``), and a month-later hold never pushes his FMD past
    the hold. His own duty and a wound tetanus are never held. The asks
    counted are ``counted_clostridial_asks``'s (quarantine-v2 round A, repair
    1: one filter for the rule and the catch-up planner); a quarantine
    tetanus follow-up is never one (FMD_SPACING_EXEMPT_STEP_KEYS, INV5: it may
    stay open to release while TT waits for stock), though a given tetanus
    dose still holds FMD 7 days.
12. QUARANTINE_DRENCH_SPACING (quarantine-v2; register H08-GAP 'quarantine
    keeps 7 days'; R11): a goat in batch quarantine on the day judged gets no
    PPR, Goat Pox, FMD, HS or CCPP (nor an unnamed vaccine) on or within 6 days
    after a drench (any macrocyclic lactone counts), on the farm's today in the
    6 days before a PENDING drench step listing her, or before her own
    re-drench after the shed's (owed from that day + 7, estimated), while a
    fluke drench or re-drench listing her is overdue (from today + 7, repair
    6), nor while her quarantine drench is owed (from her batch's day 4 with no
    protocol drench since her purchase; owed once it is given). Every list but
    a triggered one.
13. RELEASED_TODAY (quarantine-v2; OD-18 3.3; R32): no vaccine on the day a
    goat moved out of QUARANTINE (the release joins open rounds that day);
    owed from the next day. Every list but a triggered one. Judged live
    only, never stored as a list's row (LIVE_ONLY_REASONS, repair 1's
    amendment A1): from the next day the rounds she joined ask her.
14. FITNESS (Q17 decision 6, OD-18): a crew's 'Not fit today' mark: a live
    vaccine waits for any sign, a killed one for fever or illness only.
    On a batch list (quarantine-v2, R25 (4)) a mark lasts 7 days when only a
    fever or illness stops the vaccine, or when an earlier mark of hers since
    her purchase, made on a batch duty asking a live vaccine, stopped it too
    (the re-checks of days 25, 32 and 39); 14 days otherwise.
15. JUVENILE_SECOND_DOSE_SEASON (dated-repeats-and-young-stock-guards,
    register Q6, Q17; repair 1, owner research item R39): a PPR, Goat Pox or
    unnamed dose to a goat whose every valid dose of it dated before the dose
    day was given under 6 months (``juvenile_second_dose``: her second dose)
    is never given in June to September on the herd (not a round a person
    declared), kids', booster, owed and record lists, and is owed from 10
    October. A first dose is never held, nor a batch, outbreak, triggered or
    own-duty list.

Every judgement is made on one day (a record's or review's dose day): facts
dated after it are ignored, and the asks (pending duties and open rounds
still asking a clostridial dose, or a Bakrid sale male's FMD) and his owed
FMD dose count only when that day is the farm's today. give_from, the day the
dose is owed from, is always after the day judged; deferral_for raises it to
the next day, with a warning, if a rule ever returns less.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from enum import StrEnum
from types import MappingProxyType

from ..models.enums import Bucket, DeferralReason, FitnessSign
from ..models.helpers import (
    BOUGHT_FEMALE_POSSIBLE_PREGNANCY_MIN_AGE_MONTHS,
    FMD_SPACING_EXEMPT_STEP_KEYS,
)
from ..models.species import GOAT_PROFILE
from ..utils import add_months
from .bakrid_guard import (
    bakrid_catch_up_day,
    festival_hold_bakrid,
    no_fmd_from,
    vaccine_hold_bakrid,
)
from .vaccine_course import owing_round_horizon
from .young_stock import (
    JUVENILE_SECOND_DOSE_BLOCKED_MONTHS,
    KIDDING_LATEST_AFTER_EKD_DAYS,
    KIDS_ROUND_GIVE_FROM_DAY,
    NEAR_TERM_VACCINE_QUIET_DAYS,
    POSTPARTUM_VACCINE_DELAY_DAYS,
    kids_fmd_round_day,
)

_logger = logging.getLogger("goatfarm.vaccine_deferrals")

# The seeded programme names this rule reads (seed.VACCINE_TEMPLATES; the
# rule's tests hold them to the seed).
FMD = "FMD"
PPR = "PPR"
GOAT_POX = "Goat Pox"
ANTHRAX = "Anthrax"
ET = "Enterotoxaemia (ET)"
PRE_KIDDING_ET = "ET + TT pre-kidding"
TETANUS = "Tetanus (TT)"
BLACK_QUARTER = "Black Quarter"
HS = "Haemorrhagic Septicaemia (HS)"
CCPP = "CCPP"
JOHNES = "Johne's Disease"
# Never a vaccine: the rule defers no drench and no treatment (I7).
NEVER_DEFERRED_PROGRAMMES: frozenset[str] = frozenset({"Deworming", "Anti-coccidial drench"})


class ListKind(StrEnum):
    """The kind of vaccine list a goat is judged on.

    HERD: the whole-herd calendar rounds (the 15 December PPR and Goat Pox
    rounds among them), a farm's first PPR and Goat Pox rounds
    (herd-vaccines-01-cadence), owner-declared herd rounds and the
    quarantine and void catch-ups. KIDS: the young-stock
    first-dose rounds. BOOSTER: the booster rounds. OWED: the owed-dose
    rounds. BATCH: a purchase batch's protocol vaccine duties. DUTY: a goat's
    own vaccine duties (the pre-kidding ET + TT, a kid's early ET). RECORD: an
    unlinked vaccine record or review. OUTBREAK and TRIGGERED are reserved
    for herd-vaccines-02 (outbreak rounds; tetanus after a wound, surgery or a
    hard kidding): TRIGGERED is touched by DISEASE_HOLD alone.
    """

    HERD = "HERD"
    KIDS = "KIDS"
    BOOSTER = "BOOSTER"
    OWED = "OWED"
    BATCH = "BATCH"
    DUTY = "DUTY"
    RECORD = "RECORD"
    OUTBREAK = "OUTBREAK"
    TRIGGERED = "TRIGGERED"


ALL_LISTS: frozenset[ListKind] = frozenset(ListKind)
NOT_TRIGGERED_LISTS: frozenset[ListKind] = ALL_LISTS - {ListKind.TRIGGERED}
# The lists a herd's routine work asks from: the rules that know only the
# herd's pregnancy picture (EARLY_PREGNANCY, PPR_PREGNANCY_DAY_UNKNOWN) defer
# on these, never on a batch's quarantine dose days or an outbreak round.
HERD_TYPE_LISTS: frozenset[ListKind] = frozenset(
    {ListKind.HERD, ListKind.KIDS, ListKind.BOOSTER, ListKind.OWED, ListKind.RECORD}
)
MARKET_READY_LISTS: frozenset[ListKind] = frozenset(
    {ListKind.HERD, ListKind.KIDS, ListKind.BOOSTER, ListKind.OWED}
)
SPACING_LISTS: frozenset[ListKind] = ALL_LISTS - {ListKind.DUTY, ListKind.TRIGGERED}
# dated-repeats-and-young-stock-guards (register Q6): the kids' and booster
# lists, on which a clostridial dose given or listed this month holds FMD to the
# next month's kids' FMD round day.
KIDS_SPACING_LISTS: frozenset[ListKind] = frozenset({ListKind.KIDS, ListKind.BOOSTER})

# R2 (register CAL-GOAT-POX decision 4): a female this old (or of unknown
# age) may be in kid while in these pens, while a recorded service is open,
# or for a while after her purchase.
POSSIBLE_PREGNANCY_MIN_AGE_MONTHS = 6
POSSIBLE_PREGNANCY_BUCKETS: frozenset[str] = frozenset(
    {
        Bucket.BREEDING.value,
        Bucket.PREGNANCY_EARLY.value,
        Bucket.PREGNANCY_LATE.value,
        Bucket.DELIVERY.value,
    }
)
# The live vaccines never given in a possible pregnancy (Goat Pox's label,
# the seeded Anthrax note 'never to a pregnant doe'); PPR has its own rules.
POSSIBLE_PREGNANCY_LIVE_PROGRAMMES: tuple[str, ...] = (GOAT_POX, ANTHRAX)
# A purchase's open scan counts from quarantine day 30 (purchase + 29).
PURCHASE_OPEN_SCAN_MIN_DAY = 30
# A recorded service, or a purchase, stops counting once no pregnancy from it
# can still run: max_gestation_days (200) plus the 13 quiet days after.
POSSIBLE_PREGNANCY_BOUND_DAYS = GOAT_PROFILE.max_gestation_days + POSTPARTUM_VACCINE_DELAY_DAYS - 1
# Round B, repair 4: a doe visibly late pregnant is at day 100 or later
# (PREGNANCY_LATE's day), so the look stops counting that much sooner.
LATE_PREGNANT_LOOK_BOUND_DAYS = POSSIBLE_PREGNANCY_BOUND_DAYS - GOAT_PROFILE.pregnancy_late_day
# Pregnancy programme 'Service to day 41': no herd-type vaccine before day 42.
HERD_VACCINE_EARLY_PREGNANCY_DAYS = 42
# Q14, Q17: no PPR from gestation day 90.
LIVE_VACCINE_LATEST_GESTATION_DAY = 90
# CAL-FMD (3): FMD and a clostridial dose at least 7 days apart.
FMD_CLOSTRIDIAL_SPACING_DAYS = 7
FMD_CLOSTRIDIAL_PROGRAMMES: tuple[str, ...] = (ET, PRE_KIDDING_ET, TETANUS, BLACK_QUARTER)
# Q17 decision 6: the fitness rule's thresholds.
FEVER_THRESHOLD_C = 40.0
FITNESS_FAMACHA_MIN = 4
FITNESS_BCS_MIN = 2.0
# How long a mark defers: 14 days (re-checked at the first 1st or 15th after
# it); a fever or illness mark on a purchase batch's dose day 7 (OD-18: the
# quarantine's day-11 dose re-checked on day 18).
FITNESS_RECHECK_MIN_DAYS = 14
BATCH_FEVER_RECHECK_DAYS = 7
# The vet is asked to examine a goat at her second failed check (R9).
FITNESS_MAX_RECHECKS = 2
# The killed (inactivated) vaccines wait only for a fever or a sick goat
# (Q17 decision 6, CAL-FMD (4), OD-18); every other vaccine (PPR, goat pox,
# anthrax, an unnamed or unrecognised one) waits for any sign.
FITNESS_KILLED_PROGRAMMES: tuple[str, ...] = (
    FMD,
    ET,
    PRE_KIDDING_ET,
    TETANUS,
    HS,
    CCPP,
    BLACK_QUARTER,
    JOHNES,
)
FEVER_OR_ILLNESS: frozenset[str] = frozenset({FitnessSign.FEVER.value, FitnessSign.ILL.value})
# quarantine-v2 (H08-GAP, R11): the vaccines a quarantine drench keeps 7 days
# from (services/health DEWORM_GAP_PROGRAMMES), and the spacing in days.
QUARANTINE_DRENCH_GAP_PROGRAMMES: tuple[str, ...] = (PPR, GOAT_POX, FMD, HS, CCPP)
QUARANTINE_DRENCH_SPACING_DAYS = 7
# CAL-BAKRID E, CAL-FMD (5): a market-ready male's FMD is owed this long after
# the first list since his last FMD dose that left him out (on an owed list
# with no such list: after the day he became market-ready in his current
# MALE_KIDS stay). A withdrawal running at least this long past the day
# judged less one day (no sale possible within the hold) puts him out of
# the sale stream: he is dosed now.
MARKET_READY_FMD_OWED_AFTER_DAYS = 60

_QUIET_FROM_EKD_DAYS = NEAR_TERM_VACCINE_QUIET_DAYS - 1
_QUIET_AFTER_DAYS = POSTPARTUM_VACCINE_DELAY_DAYS - 1
# dated-repeats-and-young-stock-guards (R27): the last quiet day of an open
# service with no kidding or loss recorded, counted from its EKD (EKD + 18).
QUIET_UNRECORDED_KIDDING_LAST_DAY = KIDDING_LATEST_AFTER_EKD_DAYS + _QUIET_AFTER_DAYS


# ---------------------------------------------------------------------------
# Facts
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Service:
    """One recorded PENDING or CONFIRMED service of a doe, with its outcomes.

    ``ekd``: the record's expected kidding date, or the service date plus
    the gestation days (a PENDING service's). ``kidded_on``: her first
    kidding on or after the service date; ``lost_on``: an abortion's loss
    date; ``failed_on``: a not-pregnant scan's date.
    """

    service_date: date
    ekd: date
    estimated: bool = False
    pending: bool = False
    kidded_on: date | None = None
    lost_on: date | None = None
    failed_on: date | None = None

    def open_on(self, day: date) -> bool:
        """Open on ``day``: served on or before it, no kidding, abortion or
        not-pregnant result dated on or before it, and no later than the
        service + POSSIBLE_PREGNANCY_BOUND_DAYS."""
        if self.service_date > day:
            return False
        if day > self.service_date + timedelta(days=POSSIBLE_PREGNANCY_BOUND_DAYS):
            return False
        return not any(end is not None and end <= day for end in self.ends())

    def ends(self) -> tuple[date | None, ...]:
        return (self.kidded_on, self.lost_on, self.failed_on)


@dataclass(frozen=True)
class LatePregnantLook:
    """The vet's 'visibly late pregnant' tick on her live arrival check
    (quarantine-v2 round B, repair 4; Q14: no levamisole from day 100, no PPR
    from day 90): ``on`` the check's day; ``ended_on`` the first day after it
    that settled it (an OPEN or not-pregnant scan, a kidding, a loss, a scan
    or the vet's own record that dates her). Repair 5 (IR39): only evidence
    ends it, and ``wrong`` says that evidence shows she never was late (she was
    open, or the vet cleared the look, or a confirmed date puts her earlier):
    then it held on no day. Her gestation day is unknown, so she counts as day
    100 or later while the look is live, whatever the seller said: every rule
    uses the later of the look and her record
    (services/quarantine_pregnancy.late_pregnant_looks loads it)."""

    on: date
    ended_on: date | None = None
    wrong: bool = False

    def live_on(self, day: date) -> bool:
        if self.wrong:
            return False
        if not self.on <= day <= self.on + timedelta(days=LATE_PREGNANT_LOOK_BOUND_DAYS):
            return False
        return self.ended_on is None or day < self.ended_on


@dataclass(frozen=True)
class BucketMoveFact:
    """A pen move: the pen she left (None for her first placement) and the
    pen she went to, on the move's effective date."""

    effective_date: date
    from_bucket: str | None
    to_bucket: str


@dataclass(frozen=True)
class HoldAction:
    """One movement_restriction_actions row as the rule reads it: its version,
    PLACED or CLEARED, the farm-local day it was keyed in, and for a PLACED
    action the date of the live suspicion record it cites (None when it cites
    none, or its record was voided) and the disease."""

    version: int
    action: str
    on: date
    suspicion_on: date | None = None
    disease: str | None = None


@dataclass(frozen=True)
class HoldSpan:
    """A disease hold episode: held from ``start`` to the day before
    ``cleared_on`` (None: still open). ``ward``: a quarantine ward's hold
    (quarantine-v2, round C), holding her only on days she is in
    QUARANTINE."""

    start: date
    cleared_on: date | None
    disease: str | None = None
    ward: bool = False


@dataclass(frozen=True)
class Mark:
    """A crew's non-voided 'Not fit today' mark. ``on_live_batch_duty``
    (quarantine-v2, R25 (4)): made on a purchase batch's protocol step that
    asks a live vaccine (PPR, Goat Pox)."""

    marked_on: date
    signs: frozenset[str]
    mark_id: int | None = None
    on_live_batch_duty: bool = False


@dataclass(frozen=True)
class ListedAsk:
    """A dose listed for her on the farm's today (a clostridial one: ET,
    ET + TT, tetanus, Black Quarter; or a Bakrid sale male's FMD): ``kind``
    'duty' (her own PENDING duty), 'batch' (her batch's PENDING protocol
    duty), 'round' (an open herd round still asking it) or 'own' (the list
    being judged asks it too)."""

    due: date
    kind: str
    task_id: int | None = None
    title_key: str | None = None


# The name the clostridial asks had before repair 1.
ClostridialAsk = ListedAsk


@dataclass(frozen=True)
class LiveCourseDose:
    """One valid live PPR or Goat Pox dose of hers (repair 1, owner research
    item R39): its programme, its record date (the day the course reads it
    by) and whether it was given under JUVENILE_DOSE_MAX_AGE_MONTHS (never
    with no birth date), judged on the record date as the course judges it
    (services/young_stock._valid_dose, _juvenile_dose_cutoff)."""

    programme: str
    on: date
    juvenile: bool


@dataclass(frozen=True)
class DeferralFacts:
    """What the rule reads of one goat, each fact dated (see the module
    docstring): built by the facts loader, or by hand in the rule's tests."""

    animal_id: int
    tag: str = ""
    sex: str = "F"
    dob: date | None = None
    current_bucket: str = Bucket.FOUNDATION.value
    created_on: date | None = None
    bucket_moves: tuple[BucketMoveFact, ...] = ()
    purchase_on: date | None = None
    services: tuple[Service, ...] = ()
    kiddings: tuple[date, ...] = ()
    losses: tuple[date, ...] = ()
    failed_scans: tuple[date, ...] = ()
    # quarantine-v2 round B, repair 1 (IR12): the days of her certifying
    # quarantine OPEN scans (test_results.certifying_open_scans), the only
    # in-quarantine end of a possible-pregnancy guard (R20 (3)).
    certified_open_scans: tuple[date, ...] = ()
    # quarantine-v2 round B, repair 4: the vet saw her visibly late pregnant at
    # her arrival check (None: never ticked, or the check was voided).
    late_pregnant_look: LatePregnantLook | None = None
    # Her live PPR doses given at 6 months or older (or of unknown age), by
    # dose day: a seller's card dose counts.
    adult_ppr_dose_days: tuple[date, ...] = ()
    # Her live clostridial doses (FMD_CLOSTRIDIAL_PROGRAMMES), by dose day.
    clostridial_dose_days: tuple[date, ...] = ()
    clostridial_asks: tuple[ListedAsk, ...] = ()
    # Repair 1 (R37): a Bakrid sale male's live FMD doses by dose day, the FMD
    # asks listed for him on the farm's today, and whether an unsettled owed
    # FMD dose stands for him (``fmd_owed_from``: the day it is owed from;
    # None with ``fmd_owed``: owed now). Loaded only for a male of a lot in
    # the days FMD-first can fire (health_rounds.load_deferral_facts).
    fmd_dose_days: tuple[date, ...] = ()
    fmd_asks: tuple[ListedAsk, ...] = ()
    fmd_owed: bool = False
    fmd_owed_from: date | None = None
    # Repair 1 (R39): her valid live PPR and Goat Pox doses, read only when
    # the second-dose season can fire (June to September on a herd-type
    # list), and whether the list judged is a herd round a person declared
    # (no title key: the farm's outbreak tool until herd-vaccines-02).
    live_course_doses: tuple[LiveCourseDose, ...] = ()
    owner_declared_list: bool = False
    # The days judged on which he met the register's four market-ready
    # conditions (CAL-BAKRID E: MALE_KIDS, 8 months or older, 24 kg or more by
    # his weight as of the day, not kept as a sire;
    # dashboard.fmd_sale_stock_clause). A withdrawal does not count here: the
    # rule reads ``withdrawals`` itself (in_sale_stream).
    market_ready_days: frozenset[date] = frozenset()
    # On an owed list: his first market-ready day of his current MALE_KIDS
    # stay (health_rounds._market_ready_since), never restarted by a later
    # dip under 24 kg or a withdrawal.
    market_ready_since: date | None = None
    # Kept as a sire (animals.retain_as_sire): never in the sale stream.
    retain_as_sire: bool = False
    # His live records' (dose day, withdrawal_until), for the sale stream's
    # 'no sale possible within the hold' test (no_sale_within_hold).
    withdrawals: tuple[tuple[date, date], ...] = ()
    # The Bakrid festivals whose Qurbani lot he belongs to.
    qurbani_lots: frozenset[date] = frozenset()
    marks: tuple[Mark, ...] = ()
    holds: tuple[HoldSpan, ...] = ()
    # The current hold flags (movement_restricted or
    # suspected_scheduled_disease): on the farm's today they count, failing
    # closed for a flag no PLACED action dates.
    held_now: bool = False
    held_now_disease: str | None = None
    # pa-06's recorded in-contacts (none in this cluster).
    in_contact_days: frozenset[date] = frozenset()
    # dated-repeats-and-young-stock-guards: her FMD is owed from a kids' or
    # booster list's spacing hold (the anchor of her owed FMD dose, OwedDose):
    # ``fmd_spacing_owed``, so the month-later spacing has been applied once
    # and the 7-day spacing applies now; and ``fmd_spacing_hold``, the day
    # that hold owes it from (next month's kids' FMD round day), before which
    # no list gives her FMD from ``fmd_spacing_hold_from`` (the hold's
    # deferral day: a dose recorded for an earlier day, given before the
    # hold began, is not held).
    fmd_spacing_owed: bool = False
    fmd_spacing_hold: date | None = None
    fmd_spacing_hold_from: date | None = None
    # His owed FMD chain's MARKET_READY_FMD source rows as (deferred_on,
    # give_from) (health_rounds.owed_doses' OwedDose.market_holds): rows of
    # non-owed lists not skipped by a person, holding no ending exclusion of
    # him, dated after his last FMD dose. The earliest give_from among the
    # rows dated on or before the day judged is his hold (held_until).
    market_holds: tuple[tuple[date, date], ...] = ()
    # quarantine-v2 (R11, R26): her purchase batch (a goat in batch
    # quarantine), her drench dose days near the days judged (every live
    # drench record, a seller's included: the spacing is about her), the due
    # dates of the PENDING drench steps listing her (read on the farm's today
    # only; one before it is overdue, and still owed), the day her quarantine
    # drench is owed from while it is owed (her
    # batch's day 4, with no protocol drench since her purchase), and her
    # batch's release day (its day 45: the Bakrid rows on a batch list).
    quarantine_batch_id: int | None = None
    drench_days: tuple[date, ...] = ()
    listed_drench_dues: tuple[date, ...] = ()
    drench_owed_from: date | None = None
    # The day her protocol drench was given (the owed variant ends; None:
    # still owed as of the days judged).
    drench_owed_until: date | None = None
    cohort_release_day: date | None = None
    today: date | None = None


DetailValue = str | int | list[str]


@dataclass(frozen=True)
class Deferral:
    """Why the goat waits, and from when her dose is owed (None: when the
    reason ends, which no date foretells). ``estimated``: give_from is a
    projection (an expected kidding date, a duty's due date)."""

    reason: DeferralReason
    give_from: date | None
    estimated: bool = False
    detail: Mapping[str, DetailValue] = field(default_factory=lambda: MappingProxyType({}))


# ---------------------------------------------------------------------------
# Helpers (pure)
# ---------------------------------------------------------------------------
def hold_spans(actions: Sequence[HoldAction]) -> tuple[HoldSpan, ...]:
    """The disease hold episodes ``actions`` record (pa-01, R25).

    An episode begins on the farm-local day its PLACED action was keyed in,
    or on its live suspicion record's date when that is earlier (breeding's
    _uncleared_hold_began_after_sql rule), and runs until a CLEARED action of
    an equal or later version: the clearance route clears every version."""
    cleared = [action for action in actions if action.action == "CLEARED"]
    spans: list[HoldSpan] = []
    for placed in (action for action in actions if action.action == "PLACED"):
        start = placed.on
        if placed.suspicion_on is not None and placed.suspicion_on < start:
            start = placed.suspicion_on
        ends = [action.on for action in cleared if action.version >= placed.version]
        spans.append(HoldSpan(start, min(ends) if ends else None, placed.disease))
    return tuple(sorted(spans, key=lambda span: (span.start, span.cleared_on or date.max)))


def bucket_on(facts: DeferralFacts, day: date) -> str:
    """Her pen on ``day`` from her moves: the pen of her latest move on or
    before it, else the pen her first move left, else her current pen."""
    moves = sorted(facts.bucket_moves, key=lambda move: move.effective_date)
    before = [move for move in moves if move.effective_date <= day]
    if before:
        return before[-1].to_bucket
    if moves and moves[0].from_bucket is not None:
        return moves[0].from_bucket
    if moves:
        return moves[0].to_bucket
    return facts.current_bucket


def _entered_bucket_on(facts: DeferralFacts, bucket: str, day: date) -> date | None:
    """The latest day on or before ``day`` she moved into ``bucket`` (her
    created day when she was placed there with no move on record)."""
    entries = [
        move.effective_date
        for move in facts.bucket_moves
        if move.to_bucket == bucket and move.effective_date <= day
    ]
    if entries:
        return max(entries)
    return facts.created_on


def _of_age(facts: DeferralFacts, day: date) -> bool:
    """POSSIBLE_PREGNANCY_MIN_AGE_MONTHS or older on ``day``, or of unknown age."""
    return facts.dob is None or facts.dob <= add_months(day, -POSSIBLE_PREGNANCY_MIN_AGE_MONTHS)


def open_service_on(facts: DeferralFacts, day: date) -> Service | None:
    """Her latest recorded service open on ``day`` (Service.open_on)."""
    open_services = [service for service in facts.services if service.open_on(day)]
    if not open_services:
        return None
    return max(open_services, key=lambda service: service.service_date)


def pregnancy_give_from(service: Service, day: date) -> date:
    """When a dose an open pregnancy holds back is owed, judged on ``day``:
    EKD + 14 (kidding + 14 at the expected date), or, once ``day`` has
    passed it with no kidding recorded, service + 214, the day no pregnancy
    from the service can still run (always after ``day``: an open service
    stops counting after service + 213)."""
    owed = service.ekd + timedelta(days=POSTPARTUM_VACCINE_DELAY_DAYS)
    if owed > day:
        return owed
    return service.service_date + timedelta(days=POSSIBLE_PREGNANCY_BOUND_DAYS + 1)


@dataclass(frozen=True)
class PossiblePregnancy:
    """Why she may be in kid on a day (R2): her pen (``in_pen``), an open
    service (``service``), her purchase (``purchase``)."""

    in_pen: bool
    service: Service | None
    purchase: bool

    def give_from(self, facts: DeferralFacts, day: date) -> tuple[date | None, bool]:
        """When her live doses are owed: EKD + 14 with an open service (past
        it, service + 214); purchase + 214 (estimated) when only the purchase
        clause holds; else unknown."""
        if self.service is not None:
            return pregnancy_give_from(self.service, day), True
        if self.purchase and not self.in_pen and facts.purchase_on is not None:
            return facts.purchase_on + timedelta(days=POSSIBLE_PREGNANCY_BOUND_DAYS + 1), True
        return None, False

    def clause(self) -> str:
        if self.service is not None:
            return "service"
        if self.in_pen:
            return "pen"
        return "purchase"


def _purchase_clause(facts: DeferralFacts, day: date) -> bool:
    """R2 (c): bought at 3 months or older (quarantine-v2 design 4 (f),
    BOUGHT_FEMALE_POSSIBLE_PREGNANCY_MIN_AGE_MONTHS: OD-2's evidence of
    conception at 3-5 months; the herd-wide 6-month line is unchanged) or of
    unknown age; not scanned open from quarantine day 30 with no later
    service; no kidding or abortion since the purchase; no later than
    purchase + 213."""
    bought = facts.purchase_on
    if bought is None or bought > day:
        return False
    if day > bought + timedelta(days=POSSIBLE_PREGNANCY_BOUND_DAYS):
        return False
    if facts.dob is not None and facts.dob > add_months(
        bought, -BOUGHT_FEMALE_POSSIBLE_PREGNANCY_MIN_AGE_MONTHS
    ):
        return False
    scan_from = bought + timedelta(days=PURCHASE_OPEN_SCAN_MIN_DAY - 1)
    for scan in facts.failed_scans:
        if scan_from <= scan <= day and not any(
            scan < service.service_date <= day for service in facts.services
        ):
            return False
    return not any(bought <= ended <= day for ended in (*facts.kiddings, *facts.losses))


def possibly_pregnant(facts: DeferralFacts, day: date) -> PossiblePregnancy | None:
    """She may be in kid on ``day`` (R2, register CAL-GOAT-POX decision 4): a
    female 6 months or older (or of unknown age) whose pen that day is
    BREEDING, PREGNANCY_EARLY, PREGNANCY_LATE or DELIVERY, or with a recorded
    service open that day, or (quarantine-v2) bought at 3 months or older (or
    of unknown age) within the 213 days after her purchase with no open scan
    from quarantine day 30, no kidding and no abortion since. None otherwise."""
    if facts.sex != "F":
        return None
    of_age = _of_age(facts, day)
    in_pen = of_age and bucket_on(facts, day) in POSSIBLE_PREGNANCY_BUCKETS
    service = open_service_on(facts, day) if of_age else None
    purchase = _purchase_clause(facts, day)
    if not (in_pen or service is not None or purchase):
        return None
    return PossiblePregnancy(in_pen, service, purchase)


def hold_since(spans: Sequence[HoldSpan], day: date) -> date | None:
    """The start of the disease hold episode covering ``day`` (the earliest
    start among the spans covering it), or None (R25: the banner's and the
    rule's one 'since')."""
    covering = [
        span.start
        for span in spans
        if span.start <= day and (span.cleared_on is None or day < span.cleared_on)
    ]
    return min(covering) if covering else None


def held_until(facts: DeferralFacts, day: date) -> date | None:
    """His market hold as of ``day`` (RI3): the earliest give_from among his
    chain's MARKET_READY_FMD rows dated on or before ``day``, or None. A row
    written after a dose day never holds that day's dose (I12)."""
    dated = [give_from for deferred_on, give_from in facts.market_holds if deferred_on <= day]
    return min(dated) if dated else None


def no_sale_within_hold(facts: DeferralFacts, day: date) -> bool:
    """A live withdrawal running on ``day`` whose end leaves no possible sale
    within MARKET_READY_FMD_OWED_AFTER_DAYS (the earliest sale, the day after
    it ends, is at least 60 days away): under the register's own definition
    (CAL-BAKRID E, 'sale expected within 60 days') he is not market-ready."""
    hold = timedelta(days=MARKET_READY_FMD_OWED_AFTER_DAYS)
    return any(
        dosed <= day <= until and until + timedelta(days=1) >= day + hold
        for dosed, until in facts.withdrawals
    )


def in_sale_stream(facts: DeferralFacts, day: date) -> bool:
    """In the sale stream on ``day`` (RI3): market-ready that day, or a male
    not kept as a sire in MALE_KIDS that day (a weigh-in dip under 24 kg or a
    short withdrawal never takes him out); and no withdrawal rules out a sale
    within the 60-day hold."""
    stream = day in facts.market_ready_days or (
        facts.sex == "M"
        and not facts.retain_as_sire
        and bucket_on(facts, day) == Bucket.MALE_KIDS.value
    )
    return stream and not no_sale_within_hold(facts, day)


def fitness_stopping_signs(programme: str | None, signs: frozenset[str]) -> frozenset[str]:
    """The signs of a mark that stop ``programme`` (Q17 decision 6): only a
    fever or illness stops a killed vaccine; any sign stops a live,
    unrecognised or unnamed one."""
    if programme in FITNESS_KILLED_PROGRAMMES:
        return frozenset(signs & FEVER_OR_ILLNESS)
    return frozenset(signs)


def fitness_defers(programme: str | None, signs: frozenset[str]) -> bool:
    """Whether a mark of ``signs`` stops ``programme``."""
    return bool(fitness_stopping_signs(programme, signs))


def fitness_duration_days(
    programme: str | None,
    signs: frozenset[str],
    kind: ListKind,
    *,
    rechecked: bool = False,
) -> int:
    """How long a mark defers ``programme`` on a ``kind`` list (R8): 7 days on
    a batch list when only a fever or illness among its signs stops the
    vaccine (BATCH_FEVER_RECHECK_DAYS), or (quarantine-v2, R25 (4)) when
    ``rechecked``: an earlier mark of hers since her purchase, on a batch
    duty asking a live vaccine, stopped it too (days 11 -> 25 -> 32 -> 39);
    14 otherwise (FITNESS_RECHECK_MIN_DAYS)."""
    stopping = fitness_stopping_signs(programme, signs)
    if kind == ListKind.BATCH and stopping and (stopping <= FEVER_OR_ILLNESS or rechecked):
        return BATCH_FEVER_RECHECK_DAYS
    return FITNESS_RECHECK_MIN_DAYS


def rechecked_on_batch(facts: DeferralFacts, mark: Mark, programme: str | None) -> bool:
    """quarantine-v2 (R25 (4)): an earlier mark of hers than ``mark``, dated on
    or after her purchase and made on a batch duty asking a live vaccine,
    whose signs stop ``programme`` too."""
    bought = facts.purchase_on
    return any(
        earlier.on_live_batch_duty
        and earlier.marked_on < mark.marked_on
        and (bought is None or earlier.marked_on >= bought)
        and fitness_defers(programme, earlier.signs)
        for earlier in facts.marks
    )


def is_clostridial(programme: str) -> bool:
    return programme in FMD_CLOSTRIDIAL_PROGRAMMES


def lot_festival(facts: DeferralFacts, day: date) -> date | None:
    """The Bakrid whose lot the festival hold keeps him in on ``day``
    (bakrid_guard.festival_hold_bakrid, when it is one of his
    ``qurbani_lots``), or None. The one test MARKET_READY_FMD's exemption
    and FMD-first read (CAL-BAKRID E; repair 1, R37)."""
    if not facts.qurbani_lots:
        return None
    festival = festival_hold_bakrid(day)
    if festival is not None and festival in facts.qurbani_lots:
        return festival
    return None


def fmd_first_from(festival: date) -> date:
    """The first day of a Bakrid sale male's FMD-first week (repair 1, R37):
    FMD_CLOSTRIDIAL_SPACING_DAYS before his 60 days without FMD open
    (bakrid_guard.no_fmd_from), Bakrid - 67: from it an ET dose given before
    his FMD could no longer leave a day for the FMD before the hold."""
    return no_fmd_from(festival) - timedelta(days=FMD_CLOSTRIDIAL_SPACING_DAYS)


def fmd_deadline(facts: DeferralFacts, day: date) -> date | None:
    """His no-FMD day (Bakrid - 60) while ``day`` is before it, for a male of
    the lot the festival hold keeps that day (lot_festival); None otherwise."""
    festival = lot_festival(facts, day)
    if festival is None:
        return None
    deadline = no_fmd_from(festival)
    return deadline if day < deadline else None


def clostridial_first_reaches(deadline: date, dose_day: date) -> bool:
    """A clostridial dose given on ``dose_day`` still leaves a day for his
    FMD before ``deadline`` (FMD_CLOSTRIDIAL_SPACING_DAYS later): the order
    every goat keeps, ET first. False from fmd_first_from on."""
    return dose_day + timedelta(days=FMD_CLOSTRIDIAL_SPACING_DAYS) < deadline


def fmd_first_holds(programme: str | None, kind: ListKind) -> bool:
    """FMD-first may hold this dose on this list (repair 1, R37): ET, ET + TT,
    pre-kidding ET + TT, tetanus, Black Quarter or an unnamed vaccine, on a
    spacing list (never a goat's own duty or a triggered list), and never a
    tetanus-only record (a wound or castration tetanus is never held)."""
    if programme is not None and programme not in FMD_CLOSTRIDIAL_PROGRAMMES:
        return False
    if kind not in SPACING_LISTS:
        return False
    return not (programme == TETANUS and kind == ListKind.RECORD)


def fmd_feasible_from(facts: DeferralFacts, day: date, need_day: date) -> date | None:
    """The first day his FMD could be given, judged on ``day`` (repair 1,
    R37): the later of ``day``, the day his FMD is needed and every give_from
    the rule's other FMD holds of him give on the same facts (all_deferrals
    for FMD as on a herd list: a given clostridial dose, a fever or illness
    mark). None when one of them has no give_from (a disease hold): no day
    is foreseen, so nothing waits for it."""
    latest = max(day, need_day)
    for deferral in all_deferrals(facts, FMD, day, ListKind.HERD):
        if deferral.give_from is None:
            return None
        latest = max(latest, deferral.give_from)
    return latest


def juvenile_second_dose(facts: DeferralFacts, programme: str | None, day: date) -> bool:
    """A dose of ``programme`` on ``day`` is her second dose after a juvenile
    one (repair 1, R39): she has valid doses of it dated before ``day``, and
    every one of them was given under JUVENILE_DOSE_MAX_AGE_MONTHS (by its
    record date, as the course reads it). A same-day entry is no earlier
    dose; a first dose never qualifies. For an unnamed vaccine, either PPR
    or Goat Pox qualifying is enough."""
    names = (PPR, GOAT_POX) if programme is None else (programme,)
    for name in names:
        earlier = [
            dose for dose in facts.live_course_doses if dose.programme == name and dose.on < day
        ]
        if earlier and all(dose.juvenile for dose in earlier):
            return True
    return False


# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class VaccineSelector:
    """Which vaccines a rule reads: named ones (``programmes``; None: every
    named vaccine), less ``excluded``, and an unnamed one when ``unnamed``."""

    programmes: frozenset[str] | None
    unnamed: bool
    excluded: frozenset[str] = frozenset()

    def applies(self, programme: str | None) -> bool:
        if programme is None:
            return self.unnamed
        if programme in self.excluded:
            return False
        return self.programmes is None or programme in self.programmes


@dataclass(frozen=True)
class _Judged:
    facts: DeferralFacts
    programme: str | None
    day: date
    kind: ListKind
    round_due: date | None

    @property
    def on_today(self) -> bool:
        return self.facts.today is not None and self.day == self.facts.today


RuleCheck = Callable[[_Judged], "Deferral | None"]


@dataclass(frozen=True)
class DeferralRule:
    """One row of DEFERRAL_RULES, with the words the vet sign-off sheet's
    'deferrals' table states for it (docs/clinical-signoff.md)."""

    reason: DeferralReason
    vaccines: VaccineSelector
    lists: frozenset[ListKind]
    check: RuleCheck
    docs_vaccines: str
    docs_lists: str
    docs_owed_from: str


def _detail(**values: DetailValue | None) -> Mapping[str, DetailValue]:
    return MappingProxyType({key: value for key, value in values.items() if value is not None})


def _disease_hold(judged: _Judged) -> Deferral | None:
    facts, day = judged.facts, judged.day
    # quarantine-v2: a ward hold holds her only on days she is in QUARANTINE.
    in_ward = bucket_on(facts, day) == Bucket.QUARANTINE.value
    spans = [span for span in facts.holds if not span.ward or in_ward]
    since = hold_since(spans, day)
    if since is not None:
        covering = [
            span
            for span in spans
            if span.start <= day and (span.cleared_on is None or day < span.cleared_on)
        ]
        disease = next((span.disease for span in covering if span.disease), None)
        return Deferral(
            DeferralReason.DISEASE_HOLD,
            None,
            detail=_detail(disease=disease, since=since.isoformat()),
        )
    if facts.held_now and judged.on_today:
        return Deferral(
            DeferralReason.DISEASE_HOLD, None, detail=_detail(disease=facts.held_now_disease)
        )
    if day in facts.in_contact_days:
        return Deferral(DeferralReason.DISEASE_HOLD, None, detail=_detail(variant="in_contact"))
    return None


def _quiet_period(judged: _Judged) -> Deferral | None:
    facts, day = judged.facts, judged.day
    if facts.sex != "F":
        return None
    service = open_service_on(facts, day)
    # Past her expected date with no kidding or loss recorded, an open service
    # keeps her quiet through her latest planned kidding (EKD + 5) plus 13,
    # EKD + 18 (dated-repeats-and-young-stock-guards, R27: the Kidding page
    # asks for her kidding or loss from EKD), owed from EKD + 19. Her live
    # vaccines keep the possible-pregnancy rules below to service + 213, and a
    # doe still in the kidding pen stays quiet there (kidding_pen, below).
    overdue = service is not None and day > service.ekd + timedelta(
        days=QUIET_UNRECORDED_KIDDING_LAST_DAY
    )
    if (
        service is not None
        and not overdue
        and day >= service.ekd - timedelta(days=_QUIET_FROM_EKD_DAYS)
    ):
        give_from = (
            service.ekd + timedelta(days=POSTPARTUM_VACCINE_DELAY_DAYS)
            if day <= service.ekd
            else service.ekd + timedelta(days=QUIET_UNRECORDED_KIDDING_LAST_DAY + 1)
        )
        return Deferral(
            DeferralReason.QUIET_PERIOD,
            give_from,
            estimated=True,
            detail=_detail(variant="near_term", ekd=service.ekd.isoformat()),
        )
    for variant, ended in (("kidded", facts.kiddings), ("aborted", facts.losses)):
        recent = [on for on in ended if on <= day <= on + timedelta(days=_QUIET_AFTER_DAYS)]
        if recent:
            latest = max(recent)
            return Deferral(
                DeferralReason.QUIET_PERIOD,
                latest + timedelta(days=POSTPARTUM_VACCINE_DELAY_DAYS),
                detail=_detail(variant=variant, on=latest.isoformat()),
            )
    if (
        (service is None or overdue)
        and bucket_on(facts, day) == Bucket.DELIVERY.value
        and _of_age(facts, day)
    ):
        entered = _entered_bucket_on(facts, Bucket.DELIVERY.value, day)
        since = entered or date.min
        if not any(since <= ended <= day for ended in (*facts.kiddings, *facts.losses)):
            return Deferral(
                DeferralReason.QUIET_PERIOD, None, detail=_detail(variant="kidding_pen")
            )
    return None


def _bakrid(fmd: bool) -> RuleCheck:
    reason = DeferralReason.BAKRID_FMD if fmd else DeferralReason.BAKRID_VACCINE

    def check(judged: _Judged) -> Deferral | None:
        festival = vaccine_hold_bakrid(judged.day, fmd=fmd)
        if festival is None or festival not in judged.facts.qurbani_lots:
            return None
        release = judged.facts.cohort_release_day
        if (
            judged.kind == ListKind.BATCH
            and release is not None
            and release >= (bakrid_catch_up_day(festival))
        ):
            # quarantine-v2 (R26): a batch released after Bakrid + 6 is sold
            # at none of this festival: its quarantine doses are given.
            return None
        return Deferral(
            reason, bakrid_catch_up_day(festival), detail=_detail(festival=festival.isoformat())
        )

    return check


def _market_ready_fmd(judged: _Judged) -> Deferral | None:
    """R10 as revised (RI3, register CAL-FMD (5), CAL-BAKRID E): one hold per
    FMD chain, binding every market list (herd, kids', booster, owed)."""
    facts, day = judged.facts, judged.day
    if lot_festival(facts, day) is not None:
        # CAL-BAKRID E: a lot male inside the festival hold is the Bakrid
        # guard's, not left out as market-ready.
        return None
    if not in_sale_stream(facts, day):
        return None
    hold = timedelta(days=MARKET_READY_FMD_OWED_AFTER_DAYS)
    held = held_until(facts, day)
    if held is not None:
        # The first list since his last FMD dose that left him out started
        # his hold: every market list waits for it, then doses him.
        if day < held:
            return Deferral(DeferralReason.MARKET_READY_FMD, held, detail=_detail(variant="hold"))
        return None
    if judged.kind == ListKind.OWED:
        since = facts.market_ready_since
        if since is None and day in facts.market_ready_days:
            since = day
        if since is None or day >= since + hold:
            return None
        return Deferral(
            DeferralReason.MARKET_READY_FMD,
            since + hold,
            detail=_detail(variant="since", since=since.isoformat()),
        )
    if day not in facts.market_ready_days:
        # No hold has started, and a start needs his four conditions that
        # day (24 kg or more by his weight as of the day).
        return None
    asked = max(judged.round_due or day, day)
    return Deferral(DeferralReason.MARKET_READY_FMD, asked + hold, detail=_detail())


def _ppr_late_pregnancy(judged: _Judged) -> Deferral | None:
    if judged.facts.sex != "F":
        return None
    service = open_service_on(judged.facts, judged.day)
    gestation_day = (judged.day - service.service_date).days if service is not None else 0
    if service is None or gestation_day < LIVE_VACCINE_LATEST_GESTATION_DAY:
        # Repair 5 (IR39): the vet saw her late in pregnancy at arrival, whatever
        # the seller's date says: owed when evidence ends the look (no date
        # foretells it).
        look = judged.facts.late_pregnant_look
        if look is None or not look.live_on(judged.day):
            return None
        return Deferral(
            DeferralReason.PPR_LATE_PREGNANCY,
            None,
            detail=_detail(variant="arrival_look", on=look.on.isoformat()),
        )
    return Deferral(
        DeferralReason.PPR_LATE_PREGNANCY,
        pregnancy_give_from(service, judged.day),
        estimated=True,
        detail=_detail(gestation_day=gestation_day),
    )


def _has_adult_ppr_dose(facts: DeferralFacts, day: date) -> bool:
    return any(dose <= day for dose in facts.adult_ppr_dose_days)


def _possible_pregnancy_rule(reason: DeferralReason, *, adult_dose: bool | None) -> RuleCheck:
    def check(judged: _Judged) -> Deferral | None:
        found = possibly_pregnant(judged.facts, judged.day)
        if found is None:
            return None
        if adult_dose is not None and _has_adult_ppr_dose(judged.facts, judged.day) != adult_dose:
            return None
        give_from, estimated = found.give_from(judged.facts, judged.day)
        return Deferral(
            reason, give_from, estimated=estimated, detail=_detail(clause=found.clause())
        )

    return check


def _ppr_day_unknown(judged: _Judged) -> Deferral | None:
    found = possibly_pregnant(judged.facts, judged.day)
    if found is None or found.service is not None:
        return None
    if _has_adult_ppr_dose(judged.facts, judged.day):
        return None
    return Deferral(
        DeferralReason.PPR_PREGNANCY_DAY_UNKNOWN, None, detail=_detail(clause=found.clause())
    )


def _early_pregnancy(judged: _Judged) -> Deferral | None:
    if judged.facts.sex != "F":
        return None
    service = open_service_on(judged.facts, judged.day)
    if service is None:
        return None
    gestation_day = (judged.day - service.service_date).days
    if not 0 <= gestation_day < HERD_VACCINE_EARLY_PREGNANCY_DAYS:
        return None
    return Deferral(
        DeferralReason.EARLY_PREGNANCY,
        service.service_date + timedelta(days=HERD_VACCINE_EARLY_PREGNANCY_DAYS),
        estimated=service.estimated,
        detail=_detail(gestation_day=gestation_day),
    )


def counted_clostridial_asks(facts: DeferralFacts, day: date, kind: ListKind) -> list[ListedAsk]:
    """The clostridial asks of hers that hold her FMD on ``day`` (the listed
    variants of FMD_CLOSTRIDIAL_SPACING; quarantine-v2 round A, repair 1:
    the one filter the rule and the catch-up planner read). An ask counts
    only when ``day`` is the farm's today, on a spacing list, due by day + 6
    (an overdue one keeps counting while it stays pending), a round's from
    owing_round_horizon; never a quarantine tetanus follow-up
    (FMD_SPACING_EXEMPT_STEP_KEYS, INV5); and for a Bakrid sale male before
    his no-FMD day (R37) never one whose dose day leaves him no FMD day before
    it (not his own duty): his FMD goes first."""
    if facts.today is None or day != facts.today or kind not in SPACING_LISTS:
        return []
    deadline = fmd_deadline(facts, day)
    reach = day + timedelta(days=FMD_CLOSTRIDIAL_SPACING_DAYS - 1)
    horizon = owing_round_horizon(day)
    counted: list[ListedAsk] = []
    for ask in facts.clostridial_asks:
        if ask.title_key in FMD_SPACING_EXEMPT_STEP_KEYS:
            continue
        if ask.due > reach:
            continue
        if ask.kind == "round" and ask.due < horizon:
            continue
        if (
            deadline is not None
            and ask.kind != "duty"
            and not clostridial_first_reaches(deadline, max(ask.due, day))
        ):
            # R37: his FMD goes first; the clostridial side holds this dose.
            continue
        counted.append(ask)
    return counted


def overdue_clostridial_asks(facts: DeferralFacts, day: date, kind: ListKind) -> list[ListedAsk]:
    """The counted clostridial asks (counted_clostridial_asks) due before
    ``day``: pending past their day. While one stands the catch-up planner
    books no FMD (INV4): the rule would hold it on every later day until the
    ask is recorded or closed, so the FMD dose is owed undated and planned
    again then."""
    return [ask for ask in counted_clostridial_asks(facts, day, kind) if ask.due < day]


def _spacing(judged: _Judged) -> Deferral | None:
    """CAL-FMD (3): FMD waits FMD_CLOSTRIDIAL_SPACING_DAYS after a clostridial
    dose, or one listed for her. On the kids' and booster lists
    (KIDS_SPACING_LISTS; register Q6, dated-repeats-and-young-stock-guards) a
    clostridial dose given in the judged day's month, or one listed for her,
    holds FMD to the next month's kids' FMD round day (variants 'month_dose'
    and 'month_listed'): a kid listed for an ET step in a month gets its FMD
    the next month, and next month's round asks it. Once only: an FMD
    already owed from such a hold (``fmd_spacing_owed``) takes the 7-day
    spacing, so the dose is never pushed month after month; and until the
    day that hold owes it from (``fmd_spacing_hold``) no list gives her FMD
    (variant 'month_hold'), so a session day before it does not either; a
    dose recorded for a day before the hold began (``fmd_spacing_hold_from``)
    is not held.

    Repair 1 (R37), for a Bakrid sale male before his no-FMD day D
    (fmd_deadline): a month-later hold applies only while it ends before D
    (next month's kids' FMD round day, or the month hold's day, before D),
    else the 7-day spacing does; and his FMD stops waiting for a listed
    clostridial dose (not his own duty) whose dose day leaves no FMD day
    before D (clostridial_first_reaches): FMD goes first, and the other side
    (_spacing_after_fmd) holds that dose."""
    facts, day = judged.facts, judged.day
    gap = timedelta(days=FMD_CLOSTRIDIAL_SPACING_DAYS)
    deadline = fmd_deadline(facts, day)
    next_round = kids_fmd_round_day(day)
    kids = (
        judged.kind in KIDS_SPACING_LISTS
        and not facts.fmd_spacing_owed
        and (deadline is None or next_round < deadline)
    )
    month_start = day.replace(day=1)
    found: list[Deferral] = []
    if (
        facts.fmd_spacing_hold is not None
        and day < facts.fmd_spacing_hold
        and (facts.fmd_spacing_hold_from is None or day >= facts.fmd_spacing_hold_from)
        and (deadline is None or facts.fmd_spacing_hold < deadline)
    ):
        found.append(
            Deferral(
                DeferralReason.FMD_CLOSTRIDIAL_SPACING,
                facts.fmd_spacing_hold,
                detail=_detail(variant="month_hold", until=facts.fmd_spacing_hold.isoformat()),
            )
        )
    for dose in facts.clostridial_dose_days:
        this_month = kids and month_start <= dose <= day
        if this_month:
            found.append(
                Deferral(
                    DeferralReason.FMD_CLOSTRIDIAL_SPACING,
                    max(dose + gap, next_round),
                    detail=_detail(variant="month_dose", on=dose.isoformat()),
                )
            )
        elif day - timedelta(days=FMD_CLOSTRIDIAL_SPACING_DAYS - 1) <= dose <= day:
            found.append(
                Deferral(
                    DeferralReason.FMD_CLOSTRIDIAL_SPACING,
                    dose + gap,
                    detail=_detail(variant="dose", on=dose.isoformat()),
                )
            )
    if judged.on_today:
        for ask in counted_clostridial_asks(facts, day, judged.kind):
            owed = max(ask.due, day) + gap
            found.append(
                Deferral(
                    DeferralReason.FMD_CLOSTRIDIAL_SPACING,
                    max(owed, next_round) if kids else owed,
                    estimated=True,
                    detail=_detail(
                        variant="month_listed" if kids else "listed",
                        kind=ask.kind,
                        task_id=ask.task_id,
                        title_key=ask.title_key,
                        due=ask.due.isoformat(),
                    ),
                )
            )
    if not found:
        return None
    return max(found, key=lambda deferral: (deferral.give_from or date.max, deferral.estimated))


def _spacing_after_fmd(judged: _Judged) -> Deferral | None:
    """Repair 1 (owner research item R37, building R2): the clostridial side
    of CAL-FMD (3) for a Bakrid sale male (lot_festival) in the days his FMD
    goes first, for the doses fmd_first_holds admits.

    * 'fmd_first_dose', from fmd_first_from(F) to the catch-up eve: a live FMD
      dose of his in the 6 days before (or on) the day judged holds the
      dose to 7 days after it.
    * 'fmd_first_due', from fmd_first_from(F) to Bakrid - 61 and on the
      farm's today only: while his FMD is still needed before the hold (an
      FMD ask due by today + 6 and before Bakrid - 60, a round's from
      owing_round_horizon; or his unsettled owed FMD dose owed by Bakrid -
      61) and still possible (fmd_feasible_from, e, before the hold), the
      dose waits to e + 7 (estimated).

    The latest give_from wins. Each row is a pure function of the day's
    facts, whichever list or round order produced the need."""
    facts, day = judged.facts, judged.day
    if not fmd_first_holds(judged.programme, judged.kind):
        return None
    festival = lot_festival(facts, day)
    if festival is None:
        return None
    start = fmd_first_from(festival)
    if day < start or day >= bakrid_catch_up_day(festival):
        return None
    deadline = no_fmd_from(festival)
    gap = timedelta(days=FMD_CLOSTRIDIAL_SPACING_DAYS)
    found: list[Deferral] = []
    for dose in facts.fmd_dose_days:
        if day - timedelta(days=FMD_CLOSTRIDIAL_SPACING_DAYS - 1) <= dose <= day:
            found.append(
                Deferral(
                    DeferralReason.FMD_CLOSTRIDIAL_SPACING,
                    dose + gap,
                    detail=_detail(
                        variant="fmd_first_dose",
                        fmd_on=dose.isoformat(),
                        festival=festival.isoformat(),
                    ),
                )
            )
    if day < deadline and judged.on_today:
        reach = day + timedelta(days=FMD_CLOSTRIDIAL_SPACING_DAYS - 1)
        horizon = owing_round_horizon(day)
        needs = [
            ask.due
            for ask in facts.fmd_asks
            if ask.due <= reach
            and ask.due < deadline
            and not (ask.kind == "round" and ask.due < horizon)
        ]
        if facts.fmd_owed:
            owed_from = facts.fmd_owed_from or day
            if owed_from < deadline:
                needs.append(owed_from)
        if needs:
            feasible = fmd_feasible_from(facts, day, min(needs))
            if feasible is not None and feasible < deadline:
                found.append(
                    Deferral(
                        DeferralReason.FMD_CLOSTRIDIAL_SPACING,
                        feasible + gap,
                        estimated=True,
                        detail=_detail(
                            variant="fmd_first_due",
                            fmd_due=feasible.isoformat(),
                            fmd_by=(deadline - timedelta(days=1)).isoformat(),
                            festival=festival.isoformat(),
                        ),
                    )
                )
    if not found:
        return None
    return max(found, key=lambda deferral: (deferral.give_from or date.max, deferral.estimated))


def _spacing_rule(judged: _Judged) -> Deferral | None:
    """CAL-FMD (3), both sides (repair 1): FMD (or an unnamed vaccine) after
    a clostridial dose (_spacing), and for a Bakrid sale male in his
    FMD-first days a clostridial (or unnamed) dose after his FMD
    (_spacing_after_fmd). The later give_from wins."""
    found: list[Deferral] = []
    if judged.programme is None or judged.programme == FMD:
        after_clostridial = _spacing(judged)
        if after_clostridial is not None:
            found.append(after_clostridial)
    if judged.programme is None or judged.programme in FMD_CLOSTRIDIAL_PROGRAMMES:
        after_fmd = _spacing_after_fmd(judged)
        if after_fmd is not None:
            found.append(after_fmd)
    if not found:
        return None
    return max(found, key=lambda deferral: (deferral.give_from or date.max, deferral.estimated))


def _second_dose_season(judged: _Judged) -> Deferral | None:
    """Repair 1 (register Q6, Q17; owner research item R39): her second PPR,
    Goat Pox or unnamed dose after a juvenile one (juvenile_second_dose) is
    never given in June to September, judged by the dose on its dose day;
    owed from 10 October, the October kids' round's day. Never on a herd
    round a person declared (the outbreak tool until herd-vaccines-02)."""
    if judged.kind == ListKind.HERD and judged.facts.owner_declared_list:
        return None
    if judged.day.month not in JUVENILE_SECOND_DOSE_BLOCKED_MONTHS:
        return None
    if not juvenile_second_dose(judged.facts, judged.programme, judged.day):
        return None
    return Deferral(
        DeferralReason.JUVENILE_SECOND_DOSE_SEASON,
        date(judged.day.year, 10, KIDS_ROUND_GIVE_FROM_DAY),
        detail=_detail(variant="season"),
    )


def in_batch_quarantine_on(facts: DeferralFacts, day: date) -> bool:
    """She is in her purchase batch's quarantine on ``day`` (R11)."""
    return facts.quarantine_batch_id is not None and bucket_on(facts, day) == (
        Bucket.QUARANTINE.value
    )


def _quarantine_drench_spacing(judged: _Judged) -> Deferral | None:
    """quarantine-v2 (H08-GAP, R11): the variants (a drench given, one listed for
    her, one listed that is overdue), the latest give_from winning (her first
    drench still owed, which no date foretells, first of all)."""
    facts, day = judged.facts, judged.day
    if not in_batch_quarantine_on(facts, day):
        return None
    gap = timedelta(days=QUARANTINE_DRENCH_SPACING_DAYS)
    if (
        facts.drench_owed_from is not None
        and day >= facts.drench_owed_from
        and (facts.drench_owed_until is None or day < facts.drench_owed_until)
    ):
        return Deferral(
            DeferralReason.QUARANTINE_DRENCH_SPACING,
            None,
            detail=_detail(variant="owed", since=facts.drench_owed_from.isoformat()),
        )
    found: list[Deferral] = []
    for dose in facts.drench_days:
        if day - timedelta(days=QUARANTINE_DRENCH_SPACING_DAYS - 1) <= dose <= day:
            found.append(
                Deferral(
                    DeferralReason.QUARANTINE_DRENCH_SPACING,
                    dose + gap,
                    detail=_detail(variant="dose", on=dose.isoformat()),
                )
            )
    if judged.on_today:
        reach = day + timedelta(days=QUARANTINE_DRENCH_SPACING_DAYS - 1)
        for due in facts.listed_drench_dues:
            if due <= reach:
                # One whose day has passed is still owed: today at the earliest.
                found.append(
                    Deferral(
                        DeferralReason.QUARANTINE_DRENCH_SPACING,
                        max(due, day) + gap,
                        estimated=True,
                        detail=_detail(
                            variant="overdue" if due < day else "listed", due=due.isoformat()
                        ),
                    )
                )
    if not found:
        return None
    return max(found, key=lambda deferral: (deferral.give_from or date.max, deferral.estimated))


def _released_today(judged: _Judged) -> Deferral | None:
    """quarantine-v2 (OD-18 3.3, R32): she moved out of QUARANTINE on the day
    judged: no vaccine that day."""
    facts, day = judged.facts, judged.day
    if any(
        move.effective_date == day
        and move.from_bucket == Bucket.QUARANTINE.value
        and move.to_bucket != Bucket.QUARANTINE.value
        for move in facts.bucket_moves
    ):
        return Deferral(
            DeferralReason.RELEASED_TODAY,
            day + timedelta(days=1),
            detail=_detail(on=day.isoformat()),
        )
    return None


def _fitness(judged: _Judged) -> Deferral | None:
    found: list[Deferral] = []
    for mark in judged.facts.marks:
        if mark.marked_on > judged.day:
            continue
        stopping = fitness_stopping_signs(judged.programme, mark.signs)
        if not stopping:
            continue
        duration = fitness_duration_days(
            judged.programme,
            mark.signs,
            judged.kind,
            rechecked=rechecked_on_batch(judged.facts, mark, judged.programme),
        )
        if mark.marked_on < judged.day - timedelta(days=duration - 1):
            continue
        found.append(
            Deferral(
                DeferralReason.FITNESS,
                mark.marked_on + timedelta(days=duration),
                detail=_detail(
                    marked_on=mark.marked_on.isoformat(),
                    signs=sorted(stopping),
                    mark_id=mark.mark_id,
                ),
            )
        )
    if not found:
        return None
    return max(found, key=lambda deferral: deferral.give_from or date.max)


_EVERY = VaccineSelector(None, True)
_NAMED_EXCEPT_FMD = VaccineSelector(None, False, frozenset({FMD}))
_FMD_AND_UNNAMED = VaccineSelector(frozenset({FMD}), True)
_FMD = VaccineSelector(frozenset({FMD}), False)
_PPR_AND_UNNAMED = VaccineSelector(frozenset({PPR}), True)
# Repair 1: the spacing rule judges both sides (R37), the season rule an
# unnamed vaccine as either live one (R39).
_SPACED = VaccineSelector(frozenset({FMD, *FMD_CLOSTRIDIAL_PROGRAMMES}), True)
_JUVENILE = VaccineSelector(frozenset({PPR, GOAT_POX}), True)
_LIVE_AND_UNNAMED = VaccineSelector(frozenset(POSSIBLE_PREGNANCY_LIVE_PROGRAMMES), True)
_DRENCH_GAP_AND_UNNAMED = VaccineSelector(frozenset(QUARANTINE_DRENCH_GAP_PROGRAMMES), True)

_EVERY_LIST = "every list"
_EXCEPT_TRIGGERED = "every list except a triggered one"
_BAKRID_LISTS = (
    "every list except a triggered one (a purchase batch's only when its day 45 is on or "
    "before Bakrid + 6)"
)
_HERD_TYPE = "the herd, kids', booster, owed and record lists"
_PREGNANCY_OWED = (
    "kidding or abortion + 14, a not-pregnant scan, or a move out of the breeding and "
    "pregnancy pens"
)

DEFERRAL_RULES: tuple[DeferralRule, ...] = (
    DeferralRule(
        DeferralReason.DISEASE_HOLD,
        _EVERY,
        ALL_LISTS,
        _disease_hold,
        "every vaccine, an unnamed one included",
        _EVERY_LIST,
        "the first session on or after the hold is cleared",
    ),
    DeferralRule(
        DeferralReason.QUIET_PERIOD,
        _EVERY,
        NOT_TRIGGERED_LISTS,
        _quiet_period,
        "every vaccine",
        _EXCEPT_TRIGGERED,
        "the first session on or after kidding + 14 (abortion + 14)",
    ),
    DeferralRule(
        DeferralReason.BAKRID_FMD,
        _FMD_AND_UNNAMED,
        NOT_TRIGGERED_LISTS,
        _bakrid(fmd=True),
        "FMD and an unnamed vaccine",
        _BAKRID_LISTS,
        "the Bakrid catch-up day (Bakrid + 7)",
    ),
    DeferralRule(
        DeferralReason.BAKRID_VACCINE,
        _NAMED_EXCEPT_FMD,
        NOT_TRIGGERED_LISTS,
        _bakrid(fmd=False),
        "every named vaccine but FMD",
        _BAKRID_LISTS,
        "the Bakrid catch-up day (Bakrid + 7)",
    ),
    DeferralRule(
        DeferralReason.MARKET_READY_FMD,
        _FMD,
        MARKET_READY_LISTS,
        _market_ready_fmd,
        "FMD",
        "the herd, kids', booster and owed lists",
        (
            "60 days after the first list since his last FMD dose that left him out (with "
            "none, on an owed list: 60 days after he first became market-ready in the male "
            "kids pen)"
        ),
    ),
    DeferralRule(
        DeferralReason.PPR_LATE_PREGNANCY,
        _PPR_AND_UNNAMED,
        NOT_TRIGGERED_LISTS,
        _ppr_late_pregnancy,
        "PPR and an unnamed vaccine",
        _EXCEPT_TRIGGERED,
        "the first session on or after kidding + 14",
    ),
    DeferralRule(
        DeferralReason.PPR_POSSIBLE_PREGNANCY,
        _PPR_AND_UNNAMED,
        NOT_TRIGGERED_LISTS,
        _possible_pregnancy_rule(DeferralReason.PPR_POSSIBLE_PREGNANCY, adult_dose=True),
        "PPR and an unnamed vaccine",
        _EXCEPT_TRIGGERED,
        _PREGNANCY_OWED,
    ),
    DeferralRule(
        DeferralReason.LIVE_VACCINE_POSSIBLE_PREGNANCY,
        _LIVE_AND_UNNAMED,
        NOT_TRIGGERED_LISTS,
        _possible_pregnancy_rule(DeferralReason.LIVE_VACCINE_POSSIBLE_PREGNANCY, adult_dose=None),
        "Goat Pox, Anthrax and an unnamed vaccine",
        _EXCEPT_TRIGGERED,
        _PREGNANCY_OWED,
    ),
    DeferralRule(
        DeferralReason.PPR_PREGNANCY_DAY_UNKNOWN,
        _PPR_AND_UNNAMED,
        HERD_TYPE_LISTS,
        _ppr_day_unknown,
        "PPR and an unnamed vaccine",
        _HERD_TYPE,
        "her service, scan or kidding recorded",
    ),
    DeferralRule(
        DeferralReason.EARLY_PREGNANCY,
        _EVERY,
        HERD_TYPE_LISTS,
        _early_pregnancy,
        "every vaccine",
        _HERD_TYPE,
        "service + 42",
    ),
    DeferralRule(
        DeferralReason.FMD_CLOSTRIDIAL_SPACING,
        _SPACED,
        SPACING_LISTS,
        _spacing_rule,
        "FMD and an unnamed vaccine; for a Bakrid sale male in the week before his 60 days "
        "without FMD, also ET, ET + TT, tetanus and Black Quarter (a wound tetanus on a "
        "record excepted)",
        "every list except a goat's own duty and a triggered one",
        "7 days after the ET, ET + TT, tetanus or Black Quarter dose (on the kids' "
        "and booster lists, once per FMD dose: one that month, or listed, holds FMD "
        "to next month's kids' round day, never past a Bakrid sale male's 60 days "
        "without FMD); for a Bakrid sale male's ET, ET + TT, tetanus or Black Quarter "
        "in that week, 7 days after his FMD dose or after the day his FMD is due",
    ),
    DeferralRule(
        DeferralReason.QUARANTINE_DRENCH_SPACING,
        _DRENCH_GAP_AND_UNNAMED,
        NOT_TRIGGERED_LISTS,
        _quarantine_drench_spacing,
        "PPR, Goat Pox, FMD, HS, CCPP and an unnamed vaccine, for a goat in batch quarantine",
        _EXCEPT_TRIGGERED,
        "7 days after her drench (before a drench listing her in the next 6 days: 7 days "
        "after its due date; a fluke drench or re-drench whose day has passed: 7 days after "
        "today until it is given; while her quarantine drench is owed: once it is given)",
    ),
    DeferralRule(
        DeferralReason.RELEASED_TODAY,
        _EVERY,
        NOT_TRIGGERED_LISTS,
        _released_today,
        "every vaccine, an unnamed one included",
        _EXCEPT_TRIGGERED,
        "the day after she left the quarantine pen",
    ),
    DeferralRule(
        DeferralReason.FITNESS,
        _EVERY,
        NOT_TRIGGERED_LISTS,
        _fitness,
        "every vaccine (a killed one waits for a fever or illness only)",
        _EXCEPT_TRIGGERED,
        "14 days after the mark (7 on a batch dose for a fever or illness, or after an "
        "earlier failed check of hers on a live batch dose)",
    ),
    DeferralRule(
        DeferralReason.JUVENILE_SECOND_DOSE_SEASON,
        _JUVENILE,
        HERD_TYPE_LISTS,
        _second_dose_season,
        "PPR, Goat Pox and an unnamed vaccine, for a goat whose every valid dose of it was "
        "given under 6 months (her second dose)",
        "the herd (not a round a person declared), kids', booster, owed and record lists",
        "10 October",
    ),
)
DEFERRAL_ORDER: tuple[DeferralReason, ...] = tuple(rule.reason for rule in DEFERRAL_RULES)
# quarantine-v2 round A, repair 1 (INV3, amendment A1): the reasons that hold
# only on the day judged. A list's stored rows outlive their day (list_deferrals
# keeps a goat off the list for as long as her row stands), so these are never
# stored: the live rule refuses them on their own day, and from the next day
# the list asks her (RELEASED_TODAY: a goat leaving QUARANTINE today is dosed
# from tomorrow by the rounds she joined).
LIVE_ONLY_REASONS: frozenset[DeferralReason] = frozenset({DeferralReason.RELEASED_TODAY})


def _normalised(found: Deferral, day: date) -> Deferral:
    if found.give_from is not None and found.give_from <= day:
        _logger.warning(
            "vaccine deferral %s gave give_from %s on or before the day judged %s; raised",
            found.reason.value,
            found.give_from.isoformat(),
            day.isoformat(),
        )
        return replace(found, give_from=day + timedelta(days=1))
    return found


def all_deferrals(
    facts: DeferralFacts,
    programme: str | None,
    day: date,
    kind: ListKind,
    *,
    round_due: date | None = None,
) -> list[Deferral]:
    """Every rule that defers ``programme`` for the goat on ``day`` on a
    ``kind`` list, in precedence order (deferral_for's first is the one)."""
    if programme in NEVER_DEFERRED_PROGRAMMES:
        return []
    judged = _Judged(facts, programme, day, kind, round_due)
    found: list[Deferral] = []
    for rule in DEFERRAL_RULES:
        if kind not in rule.lists or not rule.vaccines.applies(programme):
            continue
        deferral = rule.check(judged)
        if deferral is not None:
            found.append(_normalised(deferral, day))
    return found


def deferral_for(
    facts: DeferralFacts,
    programme: str | None,
    day: date,
    kind: ListKind,
    *,
    round_due: date | None = None,
) -> Deferral | None:
    """The one deferral rule: why ``programme`` (None: an unnamed vaccine,
    judged as any vaccine could be) waits for this goat on ``day`` on a
    ``kind`` list, or None when she is dosed. The first applicable row of
    DEFERRAL_RULES; facts dated after ``day`` are ignored and the asks count
    only when ``day`` is the farm's today. give_from is always after
    ``day``."""
    found = all_deferrals(facts, programme, day, kind, round_due=round_due)
    return found[0] if found else None


def stored_deferral_for(
    facts: DeferralFacts,
    programme: str | None,
    day: date,
    kind: ListKind,
    *,
    round_due: date | None = None,
) -> Deferral | None:
    """The deferral a list stores as its row for the goat (INV3): the first
    of all_deferrals whose reason is not live-only (LIVE_ONLY_REASONS). A
    goat whose only reason today is live-only gets no row; the live rule
    still leaves her out today."""
    return next(
        (
            deferral
            for deferral in all_deferrals(facts, programme, day, kind, round_due=round_due)
            if deferral.reason not in LIVE_ONLY_REASONS
        ),
        None,
    )
