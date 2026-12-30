"""quarantine-v2: the dose plan of a purchase batch's goats, and its catch-ups.

OD-18 (sections 1, 3.1, 3.7, 3.8 and 4), H08-GAP and R25-R27. A goat the
protocol's steps did not dose on their day (a 'Not fit today' mark, a disease
hold, the drench spacing, FMD's spacing from a clostridial dose, an age not
yet reached) is owed the dose in quarantine on a later handling day: 11, 18,
25, 30, 32, 39, 53, then every 7 days (QUARANTINE_HANDLING_DAYS), never FMD on
the ET day (day 25), and never on the release day.

``goat_dose_plan`` is pure: for one goat and each protocol programme it
returns DONE (farm doses since arrival), COVERED (a step that will dose her
lists her), OWED (from a day, booked on a handling day, or undated: a hold or
an owed drench waits; no day within the horizon gets a vet duty),
EXCUSED (a guard of the one deferral rule: the quiet period, a pregnancy
rule, the Bakrid guard: owed after release, never given in quarantine, I11)
or NOT_APPLICABLE (a vaccine age reached only after day 39: the kids'
course gives it after release, R27).

Round A, repair 1 (INV4): the walk judges each candidate handling day D with
the one deferral rule itself, ``all_deferrals(project(goat, D), programme, D,
BATCH)``. ``project`` sets the rule's today to D and carries her pending asks
and drench steps, and every booking of the run, to D: one due on or after D
(or overdue before the business day) is still listed for her, one due in
[business day, D) counts as given on its due day. So the spacing is two-sided
(6 days before a listed drench or ET-containing dose as well as after one),
R37's FMD-first week, given tetanus and Black Quarter doses, her own
pre-kidding duty and a held goat all come from the rule, and every booking is
one the rule lists on its own day as of the latest plan run. A guard on a day
ends the walk; an open hold or an owed drench (never projected away: her
vaccines wait for it) waits, undated; any other in-quarantine reason moves on
to the next handling day. No FMD is booked while an ET-containing ask the
rule counts is already overdue (the item is owed undated, and planned again
once the ask is recorded or closes). A stored row with no give_from is the
day the walk starts from, never a verdict (INV9). ET items are planned
first, then FMD (so FMD keeps clear of her ET days), then the live vaccines.

The drench (INV7): a goat's owed quarantine drench (her batch's day 4 passed,
no protocol drench since her purchase) that no PENDING drench step lists is
booked for the next calendar day ('once it drinks'), reckoned once: her own
untouched booking keeps its day on every later run, so it is due on that day
and overdue once missed, never moved on by a sweep on its own day (repair 2);
a goat under 2 months on day 4 on the first handling day after she turns 2
months, by day 25 (R7). An owner's skip of her drench is honoured first: it
is never booked again, and the vaccines that wait for it are UNPLANNABLE,
which asks the vet.

H06-PARTIAL (R24 (1)): an ET follow-up (the ET a one-vaccine ET + TT record
left out) gives a goat her dose 1, or her booster once her first ET dose
since arrival is 14+ days before its dose day; it is that dose's only duty,
so no ET + TT catch-up asks her the same dose (and its tetanus) again.

A guard on the walk's way makes an item EXCUSED before an overdue
ET-containing ask holds FMD undated (repair 2, I11): as of the latest plan
run, the dose cannot be given in quarantine.

Round B (R20), repair 1 (IR12): a stored row of a possible-pregnancy guard
(REJUDGED_GUARDS) stays a guard verdict (EXCUSED, owed after release, I11)
unless she has a certifying OPEN scan (test_results.certifying_open_scans:
the only in-quarantine exception, R20 (3)), or, under her current facts, the
row's own reason no longer held on the row's own day (her age corrected):
only then does the walk judge the guard live and book her goat pox (or PPR)
catch-up on a later handling day. A kidding or any later end of the guard
leaves the dose owed after release.

``ensure_catch_ups`` writes the plan: first the goat-list steps' own closure
rule (quarantine_steps.settle_goat_list_steps), then one goat-list step per
catch-up key and day, merging goats, re-dating or closing the untouched steps
it booked earlier, and a vet duty for a dose no handling day can give. It
runs after a linked record, after a fitness mark on a batch step, and in the
cadence sweep (refresh_quarantine_plans). The plan is read from live
records, so a voided dose is owed again.

The Bakrid guard (R26): on a batch whose release day is on or before Bakrid +
6, a Qurbani-age male's ET booster that would fall inside the guard (Bakrid -
28) is pulled to the last handling day before it that is 14+ days after his
dose 1, and the day-25 step then leaves him out as course-complete.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from enum import StrEnum

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    MAX_TASK_TITLE_LENGTH,
    Animal,
    DeferralReason,
    Farm,
    PurchaseBatch,
    QuarantineStepKind,
    Task,
    TaskCategory,
    TaskStatus,
    VaccineDeferral,
)
from ..models.helpers import (
    FMD_SPACING_EXEMPT_STEP_KEYS,
    PLAN_HORIZON_DAYS,
    QUARANTINE_DRENCH_DAY,
    QUARANTINE_HANDLING_DAYS,
    QUARANTINE_LAST_AGE_DAY,
    QUARANTINE_LATE_DRENCH_LAST_DAY,
    QUARANTINE_LATER_HANDLING_DAYS,
    QUARANTINE_RELEASE_DAY,
)
from ..utils import today, utcnow
from . import vaccine_deferrals
from ._common import _add_task
from .bakrid_guard import vaccine_hold_bakrid
from .health import ET_TEMPLATE, PRE_KIDDING_ET_TEMPLATE, TETANUS_TEMPLATE
from .quarantine_steps import (
    COURSE_BOOSTER_MIN_DAYS,
    ET_BOOSTER_MIN_DAYS,
    add_goat_list_step,
    batch_duty_list,
    coming_drenches,
    drench_age_from,
    farm_drench_doses,
    listed_animal_ids,
    lock_quarantine,
    protocol_drench,
    quarantine_dob,
    quarantine_goats,
    set_step_goats,
    settle_goat_list_steps,
    step_of,
    step_untouched,
    vaccine_valid_from,
)
from .vaccine_course import merge_near_duplicates
from .vaccine_deferrals import Deferral, DeferralFacts, ListedAsk, ListKind

# The plan's programmes: a vaccine's dose 1 is its template name; a course's
# booster its own item. Deworming is the quarantine drench the planner owns:
# a goat under 2 months on day 4 (R7), and an owed drench no step lists
# (INV7); the drench a goat could not drink for is the record route's
# (drench_later_ids).
DEWORMING = "Deworming"
ET = ET_TEMPLATE
ET_BOOSTER = "ET booster"
FMD = vaccine_deferrals.FMD
FMD_BOOSTER = "FMD booster"
PPR = vaccine_deferrals.PPR
GOAT_POX = vaccine_deferrals.GOAT_POX
HS = vaccine_deferrals.HS
# In planning order (the clostridial doses first, then FMD, then the live
# vaccines and HS).
PLAN_ORDER: tuple[str, ...] = (DEWORMING, ET, ET_BOOSTER, FMD, FMD_BOOSTER, PPR, GOAT_POX, HS)
CATCH_UP_KEYS: Mapping[str, str] = {
    DEWORMING: "quarantine_drench_catch_up",
    ET: "quarantine_catch_up_et",
    ET_BOOSTER: "quarantine_catch_up_et_booster",
    FMD: "quarantine_catch_up_fmd",
    FMD_BOOSTER: "quarantine_catch_up_fmd_booster",
    PPR: "quarantine_catch_up_ppr",
    GOAT_POX: "quarantine_catch_up_goat_pox",
    HS: "quarantine_catch_up_hs",
}
# The vaccine each item is judged as by the one deferral rule.
_RULE_PROGRAMME: Mapping[str, str | None] = {
    DEWORMING: None,
    ET: ET,
    ET_BOOSTER: ET,
    FMD: FMD,
    FMD_BOOSTER: FMD,
    PPR: PPR,
    GOAT_POX: GOAT_POX,
    HS: HS,
}
_FMD_ITEMS: frozenset[str] = frozenset({FMD, FMD_BOOSTER})
_CLOSTRIDIAL_ITEMS: frozenset[str] = frozenset({ET, ET_BOOSTER})
# The one deferral rule's guards (I4, I11): owed after release, never given
# in quarantine.
GUARD_REASONS: frozenset[DeferralReason] = frozenset(
    {
        DeferralReason.QUIET_PERIOD,
        DeferralReason.BAKRID_FMD,
        DeferralReason.BAKRID_VACCINE,
        DeferralReason.PPR_LATE_PREGNANCY,
        DeferralReason.PPR_POSSIBLE_PREGNANCY,
        DeferralReason.LIVE_VACCINE_POSSIBLE_PREGNANCY,
    }
)
# quarantine-v2 round B (R20): the possible-pregnancy guards end in
# quarantine when a day-30 OPEN scan certifies her open
# (test_results.certifying_open_scans lifts the purchase clause), so a
# stored row with one of them is no verdict: the walk re-judges it on each
# handling day, and finds the guard again while it still holds.
REJUDGED_GUARDS: frozenset[DeferralReason] = frozenset(
    {
        DeferralReason.PPR_POSSIBLE_PREGNANCY,
        DeferralReason.LIVE_VACCINE_POSSIBLE_PREGNANCY,
    }
)
# The reasons that hold a dose in quarantine for a day (it is booked later).
QUARANTINE_REASONS: frozenset[DeferralReason] = frozenset(
    {
        DeferralReason.FITNESS,
        DeferralReason.DISEASE_HOLD,
        DeferralReason.QUARANTINE_DRENCH_SPACING,
        DeferralReason.FMD_CLOSTRIDIAL_SPACING,
        DeferralReason.RELEASED_TODAY,
    }
)
# The undated reasons the walk waits on (no date foretells their end).
_WAITING_REASONS: frozenset[DeferralReason] = frozenset(
    {DeferralReason.DISEASE_HOLD, DeferralReason.QUARANTINE_DRENCH_SPACING}
)
# The vet's look at a goat whose owed dose no handling day can give (R25 (2)).
UNPLANNED_DOSE_VET_KEY = "quarantine_unplanned_dose_vet"
UNPLANNED_DOSE_VET_TITLE = (
    "Vet: {tag} in quarantine owes {programmes} and no handling day by {last} can give it — "
    "decide her doses"
)
# R38 (2): the planner's own closure of a catch-up it booked that no goat it
# lists still needs there (dosed since, re-planned, or owed after release).
PLAN_CLOSED_SKIP_REASON = (
    "No goat it listed still needs this dose here (dosed since, re-planned or owed after release)"
)
_TAG_MAX = 50


class PlanState(StrEnum):
    DONE = "DONE"
    COVERED = "COVERED"
    OWED = "OWED"
    EXCUSED = "EXCUSED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


@dataclass(frozen=True)
class PlanItem:
    """One goat's protocol programme in the plan (see the module docstring).
    ``earliest``: the day an OWED item is owed from (None: undated);
    ``planned_on``: the day it is booked on; ``reason``: the deferral (or
    EXCUSED guard) that decided it, or OWNER_SKIPPED, UNPLANNABLE, BELOW_AGE,
    COURSE, DRENCH_OWED."""

    animal_id: int
    programme: str
    state: PlanState
    earliest: date | None = None
    planned_on: date | None = None
    reason: str | None = None
    done_on: tuple[date, ...] = ()


@dataclass(frozen=True)
class RowFacts:
    """One unsettled deferral row of hers on a batch step, as the plan reads
    it: its reason, give_from (None: undated, re-judged live from
    ``deferred_on``, INV9) and the day it was written."""

    reason: str
    give_from: date | None
    deferred_on: date


@dataclass(frozen=True)
class GoatPlanFacts:
    """What the pure plan reads of one bought goat in quarantine.

    ``doses``: her live farm doses since arrival by plan programme family
    (ET: ET-giving doses; FMD; PPR; Goat Pox; HS); ``covered``: the
    programmes a step that is not the planner's own untouched booking lists
    her for (the scheduled steps, a re-drench, a drench for a goat that could
    not drink, a follow-up, a step something was recorded on); ``rows``: her
    unsettled deferral rows on the batch's steps, by item; ``skipped``: the
    items an owner's skip of a catch-up leaves owed; ``valid_from``: the day
    each vaccine's age is reached (absent: of valid age); ``drench_from``:
    the day she reaches the drench's age (None: of age); ``drench_done``: her
    protocol drench given; ``pending_clostridial``: the clostridial asks the
    one rule reads for her, to the plan's horizon (her own duties, the
    batch's steps that list her other than the planner's own untouched
    bookings, open rounds); ``pending_drench``: the days she is still to be
    drenched by the PENDING drench steps (quarantine_steps.coming_drenches:
    today at the earliest for one that is overdue, and her own re-drench after
    the shed's; the planner's own untouched bookings left out: the run books
    them again); ``drench_booked``: the due date of the planner's own untouched
    drench booking naming her (INV7, repair 2: her owed drench's day is
    reckoned once, so that booking keeps its day);
    ``covered_off_schedule``: the items of ``covered`` a step other than a
    scheduled one lists her for (a follow-up, a catch-up something was
    recorded on): that step is the dose's duty, which the R26 pull-forward
    of the scheduled day-25 booster never doubles."""

    animal_id: int
    tag: str
    facts: DeferralFacts
    doses: Mapping[str, tuple[date, ...]] = field(default_factory=dict)
    covered: frozenset[str] = frozenset()
    rows: Mapping[str, tuple[RowFacts, ...]] = field(default_factory=dict)
    skipped: frozenset[str] = frozenset()
    valid_from: Mapping[str, date] = field(default_factory=dict)
    drench_from: date | None = None
    drench_done: bool = False
    pending_clostridial: tuple[ListedAsk, ...] = ()
    pending_drench: tuple[date, ...] = ()
    # The items whose scheduled step has closed: with no dose, no row and no
    # age reason left (a voided dose, a goat back in quarantine), the dose is
    # owed from today.
    closed: frozenset[str] = frozenset()
    drench_booked: date | None = None
    covered_off_schedule: frozenset[str] = frozenset()


@dataclass(frozen=True)
class BatchPlanFacts:
    """The batch's dates the plan reads: its anchor (day 1 of day 4 and
    later), purchase date, whether its protocol gives HS, and today."""

    anchor: date
    bought: date
    hs: bool
    today: date

    def day(self, number: int) -> date:
        """Protocol day ``number`` (day 4 and later from the anchor)."""
        start = self.bought if number <= 3 else self.anchor
        return start + timedelta(days=number - 1)

    @property
    def release_day(self) -> date:
        return self.day(QUARANTINE_RELEASE_DAY)

    @property
    def horizon(self) -> date:
        return self.release_day + timedelta(days=PLAN_HORIZON_DAYS)

    @property
    def et_day(self) -> date:
        """Day 25, the ET booster day: no FMD for any goat (R18 (4))."""
        return self.day(25)

    def handling_days(self) -> list[date]:
        """11, 18, 25, 30, 32, 39, 53, then every 7 days, to the horizon."""
        days = [self.day(number) for number in QUARANTINE_HANDLING_DAYS]
        later = days[-1] + timedelta(days=QUARANTINE_LATER_HANDLING_DAYS)
        while later <= self.horizon:
            days.append(later)
            later += timedelta(days=QUARANTINE_LATER_HANDLING_DAYS)
        return [day for day in days if day <= self.horizon]


def project(
    goat: GoatPlanFacts,
    day: date,
    *,
    business_day: date,
    booked_clostridial: Sequence[date] = (),
    booked_drench: Sequence[date] = (),
) -> DeferralFacts:
    """Her deferral facts as the one rule would read them on ``day`` (INV4):
    today = ``day``; her pending clostridial asks and the run's ET bookings
    (as batch asks) due on or after ``day``, or already overdue on the
    business day, still listed for her, and those due in [business day,
    ``day``) counted as given on their due day; her pending and booked drench
    days likewise. A quarantine tetanus follow-up is no ask (INV5). Her owed
    drench is never projected away: while it is owed her gap vaccines wait."""
    asks = [
        ask for ask in goat.pending_clostridial if ask.title_key not in FMD_SPACING_EXEMPT_STEP_KEYS
    ]
    asks.extend(
        ListedAsk(due, "batch", None, CATCH_UP_KEYS[ET]) for due in sorted(set(booked_clostridial))
    )
    listed = tuple(ask for ask in asks if ask.due >= day or ask.due < business_day)
    passed = {ask.due for ask in asks if business_day <= ask.due < day}
    drenches = {*goat.pending_drench, *booked_drench}
    return replace(
        goat.facts,
        today=day,
        clostridial_asks=listed,
        clostridial_dose_days=tuple(sorted({*goat.facts.clostridial_dose_days, *passed})),
        listed_drench_dues=tuple(sorted(due for due in drenches if due >= day)),
        drench_days=tuple(
            sorted(
                {*goat.facts.drench_days, *(due for due in drenches if business_day <= due < day)}
            )
        ),
    )


@dataclass(frozen=True)
class _Walk:
    day: date | None
    excused: DeferralReason | None = None
    waits: DeferralReason | None = None
    waiting: Deferral | None = None


def _walk(
    goat: GoatPlanFacts,
    batch: BatchPlanFacts,
    item: str,
    earliest: date,
    *,
    booked_clostridial: Sequence[date] = (),
    booked_drench: Sequence[date] = (),
    last: date | None = None,
) -> _Walk:
    """next_handling_day: the first handling day on or after ``earliest`` (and
    on or after today), never FMD on the ET day, on which the one deferral
    rule, judging her facts projected to that day (``project``), finds no
    in-quarantine reason; a guard ends the walk (EXCUSED); an open hold or an
    owed drench waits (undated)."""
    programme = _RULE_PROGRAMME[item]
    floor = max(earliest, batch.today)
    for day in batch.handling_days():
        if day < floor or (last is not None and day > last):
            continue
        if item == DEWORMING:
            if day in goat.pending_drench:
                # Repair 5: never on the day of another drench of hers (the
                # fluke drench): two drenches on two days (Q18).
                continue
            return _Walk(day)
        if item in _FMD_ITEMS and day == batch.et_day:
            continue
        seen = project(
            goat,
            day,
            business_day=batch.today,
            booked_clostridial=booked_clostridial,
            booked_drench=booked_drench,
        )
        found = vaccine_deferrals.all_deferrals(seen, programme, day, ListKind.BATCH)
        guard = next((deferral for deferral in found if deferral.reason in GUARD_REASONS), None)
        if guard is not None:
            return _Walk(None, excused=guard.reason)
        blocking = [deferral for deferral in found if deferral.reason in QUARANTINE_REASONS]
        if blocking:
            waiting = next(
                (
                    deferral
                    for deferral in blocking
                    if deferral.give_from is None and deferral.reason in _WAITING_REASONS
                ),
                None,
            )
            if waiting is not None:
                return _Walk(None, waits=waiting.reason, waiting=waiting)
            continue
        return _Walk(day)
    return _Walk(None)


def _et_booster_target(dose1: date, batch: BatchPlanFacts) -> date:
    """R12: the ET booster 14 days after dose 1, aiming at 21 when that costs
    no release day (its dose is still 14 days old on the release day)."""
    aimed = dose1 + timedelta(days=21)
    days = [day for day in batch.handling_days() if day >= aimed]
    if days and days[0] + timedelta(days=ET_BOOSTER_MIN_DAYS) <= batch.release_day:
        return aimed
    return dose1 + timedelta(days=ET_BOOSTER_MIN_DAYS)


def _bakrid_pull_forward(
    goat: GoatPlanFacts,
    batch: BatchPlanFacts,
    dose1: date,
    booster_day: date,
    booked_clostridial: Sequence[date],
    booked_drench: Sequence[date],
) -> date | None:
    """R26: his ET booster day falls inside the Bakrid guard on a batch list:
    the last handling day before the guard 14+ days after dose 1 (and from
    today), with no in-quarantine reason; None when there is none."""
    found = vaccine_deferrals.all_deferrals(goat.facts, ET, booster_day, ListKind.BATCH)
    if not any(deferral.reason == DeferralReason.BAKRID_VACCINE for deferral in found):
        return None
    festival = vaccine_hold_bakrid(booster_day, fmd=False)
    if festival is None:
        return None
    window = festival - timedelta(days=28)
    candidates = [
        day
        for day in batch.handling_days()
        if dose1 + timedelta(days=ET_BOOSTER_MIN_DAYS) <= day < window and day >= batch.today
    ]
    for day in reversed(candidates):
        seen = project(
            goat,
            day,
            business_day=batch.today,
            booked_clostridial=booked_clostridial,
            booked_drench=booked_drench,
        )
        deferrals = vaccine_deferrals.all_deferrals(seen, ET, day, ListKind.BATCH)
        if not any(deferral.reason in QUARANTINE_REASONS | GUARD_REASONS for deferral in deferrals):
            return day
    return None


def _drench_owed_now(goat: GoatPlanFacts, business_day: date) -> bool:
    """Her quarantine drench is owed on the business day (from her batch's day
    4, or the day she turns 2 months by day 25; not given since)."""
    facts = goat.facts
    return (
        facts.drench_owed_from is not None
        and facts.drench_owed_from <= business_day
        and (facts.drench_owed_until is None or business_day < facts.drench_owed_until)
    )


def _rejudged(goat: GoatPlanFacts, item: str, row: RowFacts) -> bool:
    """IR12: whether a stored guard's row is re-judged live: under her current
    facts its own reason did not hold on its own day (repair 5, every guard: a
    quiet period reckoned from a wrong date, a late-pregnancy look the vet
    cleared, a Bakrid male whose age was corrected), or, for a
    possible-pregnancy guard, she has a certifying OPEN scan (R20 (3)).
    Otherwise the row is the guard's verdict (EXCUSED, owed after release): an
    open scan after a kidding or loss reopens nothing (I11)."""
    reason = DeferralReason(row.reason)
    if reason not in GUARD_REASONS:
        return False
    if reason in REJUDGED_GUARDS and goat.facts.certified_open_scans:
        return True
    programme = _RULE_PROGRAMME.get(item)
    day = row.deferred_on
    found = vaccine_deferrals.all_deferrals(
        replace(goat.facts, today=day), programme, day, ListKind.BATCH
    )
    return not any(deferral.reason.value == row.reason for deferral in found)


def goat_dose_plan(goat: GoatPlanFacts, batch: BatchPlanFacts) -> dict[str, PlanItem]:
    """The goat's plan, {item: PlanItem}, in PLAN_ORDER (pure)."""
    plan: dict[str, PlanItem] = {}
    booked_drench: list[date] = []
    booked_clostridial: list[date] = []
    last_age_day = batch.day(QUARANTINE_LAST_AGE_DAY)
    # INV4: an ET-containing ask the rule counts, already overdue on the
    # business day: no FMD is booked while it stands.
    fmd_waits = bool(
        vaccine_deferrals.overdue_clostridial_asks(
            replace(
                goat.facts,
                today=batch.today,
                clostridial_asks=tuple(goat.pending_clostridial),
            ),
            batch.today,
            ListKind.BATCH,
        )
    )

    def item_of(
        item: str,
        state: PlanState,
        *,
        earliest: date | None = None,
        planned_on: date | None = None,
        reason: str | None = None,
        done_on: tuple[date, ...] = (),
    ) -> PlanItem:
        found = PlanItem(
            goat.animal_id,
            item,
            state,
            earliest=earliest,
            planned_on=planned_on,
            reason=reason,
            done_on=done_on,
        )
        plan[item] = found
        return found

    def drench_skipped() -> bool:
        drench = plan.get(DEWORMING)
        return drench is not None and drench.reason == "OWNER_SKIPPED"

    def book(item: str, earliest: date, reason: str | None, last: date | None = None) -> None:
        walk = _walk(
            goat,
            batch,
            item,
            earliest,
            booked_clostridial=booked_clostridial,
            booked_drench=booked_drench,
            last=last,
        )
        if walk.excused is not None:
            # I11 (repair 2: before the overdue-ask wait below): a guard on
            # the walk's way, with her facts as they stand, means the dose
            # cannot be given in quarantine: owed after release.
            item_of(item, PlanState.EXCUSED, earliest=earliest, reason=walk.excused.value)
        elif item in _FMD_ITEMS and fmd_waits:
            # INV4: an ET-containing ask already overdue: no FMD is booked
            # while it stands (planned again once it is recorded or closes).
            item_of(
                item,
                PlanState.OWED,
                earliest=earliest,
                reason=DeferralReason.FMD_CLOSTRIDIAL_SPACING.value,
            )
        elif walk.waits is not None:
            owed_drench = (
                walk.waiting is not None
                and walk.waits == DeferralReason.QUARANTINE_DRENCH_SPACING
                and walk.waiting.detail.get("variant") == "owed"
            )
            if owed_drench and drench_skipped():
                # INV7, R25 (2): her drench, which this dose waits for, was
                # skipped by the owner: nothing will give it, so the vet
                # decides her doses.
                item_of(item, PlanState.OWED, earliest=earliest, reason="UNPLANNABLE")
            else:
                item_of(item, PlanState.OWED, reason=walk.waits.value)
        elif walk.day is None:
            item_of(item, PlanState.OWED, earliest=earliest, reason="UNPLANNABLE")
        else:
            item_of(item, PlanState.OWED, earliest=earliest, planned_on=walk.day, reason=reason)
            if item == DEWORMING:
                booked_drench.append(walk.day)
            if item in _CLOSTRIDIAL_ITEMS:
                booked_clostridial.append(walk.day)

    def from_rows(item: str, fallback: date | None, fallback_reason: str | None) -> None:
        """An item a step left her out of: by its rows (a guard: EXCUSED;
        otherwise booked from the latest of their give_from, or their day
        when undated, INV9: re-judged live), else from ``fallback``. A
        guard's row that did not hold (``_rejudged``) counts by its day only:
        the walk judges her live."""
        if item in goat.skipped:
            item_of(item, PlanState.OWED, reason="OWNER_SKIPPED")
            return
        rows = goat.rows.get(item, ())
        if rows:
            guard = next(
                (
                    row
                    for row in rows
                    if DeferralReason(row.reason) in GUARD_REASONS
                    and not _rejudged(goat, item, row)
                ),
                None,
            )
            if guard is not None:
                item_of(item, PlanState.EXCUSED, earliest=guard.give_from, reason=guard.reason)
                return

            def row_day(row: RowFacts) -> date:
                if _rejudged(goat, item, row):
                    return row.deferred_on
                return row.give_from or row.deferred_on

            start = max(row_day(row) for row in rows)
            latest = max(rows, key=lambda row: (row_day(row), row.deferred_on))
            if fallback is not None:
                start = max(start, fallback)
            rejudged = [row for row in rows if _rejudged(goat, item, row)]
            floor = max(start, batch.today)
            if rejudged and not any(day >= floor for day in batch.handling_days()):
                # No handling day left to re-judge it on: the guard's stored
                # verdict stands (owed after release).
                stored = max(rejudged, key=lambda row: row.deferred_on)
                item_of(item, PlanState.EXCUSED, earliest=stored.give_from, reason=stored.reason)
                return
            book(item, start, latest.reason)
            return
        if fallback is not None:
            book(item, fallback, fallback_reason)
        elif item in goat.closed:
            book(item, batch.today, "STEP_CLOSED")

    # The quarantine drench (INV7; R7, R10, R38 (2)): an owner's skip first.
    if goat.drench_done:
        item_of(DEWORMING, PlanState.DONE)
    elif DEWORMING in goat.covered:
        item_of(DEWORMING, PlanState.COVERED)
    elif DEWORMING in goat.skipped:
        item_of(DEWORMING, PlanState.OWED, reason="OWNER_SKIPPED")
    elif goat.drench_from is not None and goat.drench_from > batch.day(QUARANTINE_DRENCH_DAY):
        # R7: a goat under 2 months on day 4 that turns 2 months by day 25, on
        # the first handling day after. Repair 5: from then on it is owed until
        # it is given: her booked day stands, overdue once missed, and only
        # another drench of hers on that day moves it.
        if goat.drench_from > batch.day(QUARANTINE_LATE_DRENCH_LAST_DAY):
            item_of(DEWORMING, PlanState.NOT_APPLICABLE, reason="AFTER_DAY_25")
        elif (
            goat.drench_booked is not None
            and goat.drench_booked >= goat.drench_from
            and goat.drench_booked not in goat.pending_drench
        ):
            item_of(
                DEWORMING,
                PlanState.OWED,
                earliest=goat.drench_from,
                planned_on=goat.drench_booked,
                reason="BELOW_DRENCH_AGE",
            )
            booked_drench.append(goat.drench_booked)
        else:
            book(DEWORMING, goat.drench_from, "BELOW_DRENCH_AGE")
    elif _drench_owed_now(goat, batch.today):
        # Owed now with no step listing her: tomorrow, a calendar day (the
        # register's day-4 row: drenched 'once it drinks'), reckoned once
        # (repair 2): her own untouched booking keeps its day, due on that
        # day and overdue once missed, never moved on by a later run (one
        # dated later, an under-2-month booking whose age was corrected, is
        # brought to tomorrow).
        tomorrow = batch.today + timedelta(days=1)
        planned = min(goat.drench_booked, tomorrow) if goat.drench_booked else tomorrow
        if planned > batch.horizon:
            item_of(DEWORMING, PlanState.OWED, reason="UNPLANNABLE")
        else:
            item_of(
                DEWORMING,
                PlanState.OWED,
                earliest=planned,
                planned_on=planned,
                reason="DRENCH_OWED",
            )
            booked_drench.append(planned)
    # Dose 1 then the booster of each course; then the live vaccines.
    courses = ((ET, ET_BOOSTER), (FMD, FMD_BOOSTER))
    for dose1_item, booster_item in courses:
        family = ET if dose1_item == ET else FMD
        given = sorted(goat.doses.get(family, ()))
        if given:
            item_of(dose1_item, PlanState.DONE, done_on=tuple(given))
        elif dose1_item in goat.covered:
            item_of(dose1_item, PlanState.COVERED)
        else:
            valid = goat.valid_from.get(family)
            if valid is not None and valid > last_age_day:
                item_of(dose1_item, PlanState.NOT_APPLICABLE, earliest=valid, reason="AFTER_DAY_39")
            else:
                from_rows(
                    dose1_item,
                    valid if valid is not None and valid > batch.today else None,
                    "BELOW_AGE",
                )
        # The booster.
        if family == ET:
            groups = merge_near_duplicates(given, lambda day: day)
            boosted = len(groups) >= 2
            first = groups[0][0] if groups else None
        else:
            first = given[0] if given else None
            boosted = first is not None and any(
                day >= first + timedelta(days=COURSE_BOOSTER_MIN_DAYS) for day in given
            )
        if boosted:
            item_of(booster_item, PlanState.DONE, done_on=tuple(given))
            continue
        if booster_item in goat.covered:
            # R26: the pull-forward moves the scheduled day-25 booster only;
            # a booster another step gives her (an ET follow-up, H06-PARTIAL;
            # a catch-up something was recorded on) is that dose's duty.
            if family == ET and first is not None and booster_item not in goat.covered_off_schedule:
                pulled = _bakrid_pull_forward(
                    goat, batch, first, batch.et_day, booked_clostridial, booked_drench
                )
                if pulled is not None:
                    item_of(
                        booster_item,
                        PlanState.OWED,
                        earliest=pulled,
                        planned_on=pulled,
                        reason="BAKRID",
                    )
                    booked_clostridial.append(pulled)
                    continue
            item_of(booster_item, PlanState.COVERED)
            continue
        # Dose 1 may have no plan item at all: still on its pending step's
        # list (no dose, no row, no booking yet).
        dose1 = plan.get(dose1_item)
        first_day = first or (dose1.planned_on if dose1 is not None else None)
        if first_day is None:
            # No dose 1 yet, nor one booked: the booster follows it.
            continue
        target = (
            _et_booster_target(first_day, batch)
            if family == ET
            else first_day + timedelta(days=COURSE_BOOSTER_MIN_DAYS)
        )
        if booster_item in goat.rows or booster_item in goat.skipped:
            from_rows(booster_item, target, "COURSE")
        else:
            book(booster_item, target, "COURSE")
    for item in (PPR, GOAT_POX, HS):
        if item == HS and not batch.hs:
            continue
        given = sorted(goat.doses.get(item, ()))
        if given:
            item_of(item, PlanState.DONE, done_on=tuple(given))
            continue
        if item in goat.covered:
            item_of(item, PlanState.COVERED)
            continue
        valid = goat.valid_from.get(item)
        if valid is not None and valid > last_age_day:
            item_of(item, PlanState.NOT_APPLICABLE, earliest=valid, reason="AFTER_DAY_39")
            continue
        from_rows(item, valid if valid is not None and valid > batch.today else None, "BELOW_AGE")
    return plan


# ---------------------------------------------------------------------------
# The database side
# ---------------------------------------------------------------------------
_FAMILY_OF: Mapping[str, str] = {
    ET_TEMPLATE: ET,
    PRE_KIDDING_ET_TEMPLATE: ET,
    FMD: FMD,
    PPR: PPR,
    GOAT_POX: GOAT_POX,
    HS: HS,
}


ET_FOLLOW_UP_KEY = "quarantine_et_follow_up"
FLUKE_DRENCH_KEY = "quarantine_fluke_drench"


def _step_items(task: Task) -> tuple[str, ...]:
    """The plan items a batch step gives (a booster step its booster; an ET
    follow-up its dose 1 here, each goat's own item by et_follow_up_item)."""
    step = step_of(task)
    if step is None:
        return ()
    if task.category == TaskCategory.DEWORMING.value:
        # Triclabendazole treats liver fluke only: a fluke duty never stands for
        # her four drugs (repair 5).
        if task.title_key == FLUKE_DRENCH_KEY or (task.title_args or {}).get("fluke"):
            return ()
        return (DEWORMING,)
    if step.booster_of == ET_TEMPLATE:
        return (ET_BOOSTER,)
    if step.booster_of == FMD:
        return (FMD_BOOSTER,)
    if step.booster_of is not None:
        return ()
    key = task.title_key or ""
    if key in ("quarantine_tt_follow_up",):
        return ()
    if key == ET_FOLLOW_UP_KEY:
        return (ET,)
    from .health import template_names_for_task

    names = template_names_for_task(task.title, task.category)
    return tuple(_FAMILY_OF[name] for name in names if name in _FAMILY_OF)


def et_follow_up_item(et_doses: Sequence[date], dose_day: date) -> str:
    """H06-PARTIAL (R24 (1), repair 2): the plan item an ET follow-up gives a
    goat on ``dose_day``: her ET booster once her first ET dose since arrival
    (``et_doses``, farm doses) is ET_BOOSTER_MIN_DAYS or more before it (the
    follow-up of a one-vaccine booster record is the booster's only duty),
    otherwise her dose 1 (a dose that close would join her dose 1)."""
    if et_doses and min(et_doses) + timedelta(days=ET_BOOSTER_MIN_DAYS) <= dose_day:
        return ET_BOOSTER
    return ET


def _goat_items(
    task: Task, items: tuple[str, ...], et_doses: Sequence[date], dose_day: date
) -> tuple[str, ...]:
    """The plan items ``task`` gives one goat (an ET follow-up by her doses)."""
    if (task.title_key or "") == ET_FOLLOW_UP_KEY and step_of(task) is not None:
        return (et_follow_up_item(et_doses, dose_day),)
    return items


def _row_item(row: VaccineDeferral, task: Task) -> str | None:
    """The plan item a deferral row of a batch step stands for."""
    step = step_of(task)
    if row.programme == TETANUS_TEMPLATE:
        return None
    family = _FAMILY_OF.get(row.programme)
    if family is None:
        return None
    if step is not None and step.booster_of is not None:
        return ET_BOOSTER if family == ET else FMD_BOOSTER if family == FMD else None
    return family


async def _batch_facts(
    db: AsyncSession, batch: PurchaseBatch, goats: Sequence[Animal], business_day: date
) -> tuple[BatchPlanFacts, dict[int, GoatPlanFacts], list[Task]]:
    """Load the plan's facts for the batch's goats in quarantine."""
    from .health_rounds import _clostridial_asks, load_deferral_facts, vaccine_dose_lines

    anchor = batch.protocol_anchor_date or batch.date
    plan_batch = BatchPlanFacts(anchor, batch.date, bool(batch.hs_in_protocol), business_day)
    ids = [goat.id for goat in goats]
    steps = list(
        (
            await db.execute(
                select(Task)
                .where(Task.farm_id == batch.farm_id, Task.purchase_batch_id == batch.id)
                .order_by(Task.id)
            )
        ).scalars()
    )
    candidate_days = sorted({business_day, *plan_batch.handling_days()})
    programmes: list[str | None] = [ET, FMD, PPR, GOAT_POX, HS]
    facts = await load_deferral_facts(
        db,
        batch.farm_id,
        ids,
        candidate_days,
        programmes,
        today=business_day,
        kind=ListKind.BATCH,
    )
    # Farm doses since arrival (never a seller's), by family.
    doses: dict[int, dict[str, list[date]]] = {}
    for line in await vaccine_dose_lines(db, batch.farm_id, ids, since=batch.date):
        if line.seller:
            continue
        for name in line.programmes:
            family = _FAMILY_OF.get(name)
            if family is not None:
                doses.setdefault(line.animal_id, {}).setdefault(family, []).append(line.dose_day)
    drenches = await farm_drench_doses(
        db, batch.farm_id, ids, since=batch.date + timedelta(days=1), upto=plan_batch.horizon
    )
    # The steps' lists and the deferral rows on them.
    rows_by_task: dict[int, list[VaccineDeferral]] = {}
    for row in (
        await db.execute(
            select(VaccineDeferral)
            .where(
                VaccineDeferral.farm_id == batch.farm_id,
                VaccineDeferral.task_id.in_([step.id for step in steps] or [0]),
            )
            .order_by(VaccineDeferral.deferred_on, VaccineDeferral.id)
        )
    ).scalars():
        rows_by_task.setdefault(row.task_id, []).append(row)
    covered: dict[int, set[str]] = {}
    covered_off: dict[int, set[str]] = {}
    drench_due: dict[int, list[date]] = {}
    drench_booked: dict[int, list[date]] = {}
    skipped: dict[int, set[str]] = {}
    closed_items: set[str] = set()

    def et_doses_of(animal_id: int) -> list[date]:
        return doses.get(animal_id, {}).get(ET, [])

    # The planner's own untouched bookings: the run books them again, so
    # they are neither cover nor asks of the run's projection.
    own_untouched: set[int] = set()
    for task in steps:
        step = step_of(task)
        if step is None or task.category not in (
            TaskCategory.VACCINE.value,
            TaskCategory.DEWORMING.value,
        ):
            continue
        items = _step_items(task)
        if step.kind == QuarantineStepKind.SCHEDULED and task.status != TaskStatus.PENDING.value:
            closed_items.update(items)
        if task.status == TaskStatus.SKIPPED.value and task.skipped_by_id is not None:
            # R38 (2): an owner's skip of a catch-up leaves its doses owed
            # (an ET follow-up's: the dose it gave her, repair 2).
            if step.kind == QuarantineStepKind.GOAT_LIST:
                for animal_id in listed_animal_ids(task) or ():
                    skipped.setdefault(animal_id, set()).update(
                        _goat_items(task, items, et_doses_of(animal_id), task.due_date)
                    )
            continue
        if task.status != TaskStatus.PENDING.value:
            continue
        untouched_booking = (
            step.kind == QuarantineStepKind.GOAT_LIST
            and _planner_booking(task)
            and await step_untouched(db, task)
        )
        if untouched_booking:
            own_untouched.add(task.id)
            if task.title_key == CATCH_UP_KEYS[DEWORMING]:
                # INV7, repair 2: her owed drench's booked day stands.
                for animal_id in listed_animal_ids(task) or ():
                    drench_booked.setdefault(animal_id, []).append(task.due_date)
            continue
        dose_day = max(business_day, task.due_date)
        duty = await batch_duty_list(db, task, goats, dose_day)
        deferred_here = {row.animal_id for row in rows_by_task.get(task.id, [])}
        if task.category == TaskCategory.DEWORMING.value:
            for animal_id, due in coming_drenches(task, duty, business_day).items():
                # An overdue one is given today at the earliest.
                drench_due.setdefault(animal_id, []).append(max(business_day, due))
        for animal_id in duty.listed_ids:
            if animal_id in deferred_here:
                continue
            given = _goat_items(task, items, et_doses_of(animal_id), dose_day)
            covered.setdefault(animal_id, set()).update(given)
            if step.kind != QuarantineStepKind.SCHEDULED:
                covered_off.setdefault(animal_id, set()).update(given)
    # The clostridial asks the rule reads for each goat, to the horizon
    # (her own duties, the batch's steps that list her, open rounds).
    asks: dict[int, list[ListedAsk]] = {}
    for animal_id, ask in await _clostridial_asks(
        db,
        batch.farm_id,
        ids,
        today=business_day,
        list_task=None,
        reach=plan_batch.horizon,
    ):
        if ask.task_id is not None and ask.task_id in own_untouched:
            continue
        asks.setdefault(animal_id, []).append(ask)
    ages = await _first_dose_ages(db)
    goats_facts: dict[int, GoatPlanFacts] = {}
    for goat in goats:
        goat_facts = facts.get(goat.id)
        if goat_facts is None:
            continue
        own = {family: tuple(sorted(days)) for family, days in doses.get(goat.id, {}).items()}
        # Her unsettled rows: every row per item with no dose of its family
        # on or after the day it was written (INV9: an undated one is only
        # the day the walk starts from).
        rows: dict[str, list[RowFacts]] = {}
        for task in steps:
            for row in rows_by_task.get(task.id, []):
                if row.animal_id != goat.id:
                    continue
                item = _row_item(row, task)
                if item is None:
                    continue
                if item == ET:
                    # An ET follow-up's row stands for the dose it gives her.
                    item = _goat_items(
                        task, (ET,), own.get(ET, ()), max(task.due_date, row.deferred_on)
                    )[0]
                family = ET if item in (ET, ET_BOOSTER) else FMD if item in _FMD_ITEMS else item
                if any(day >= row.deferred_on for day in own.get(family, ())):
                    continue
                rows.setdefault(item, []).append(
                    RowFacts(row.reason, row.give_from, row.deferred_on)
                )
        dob = quarantine_dob(goat)
        valid = {
            family: day
            for family in (ET, FMD, PPR, GOAT_POX, HS)
            if (day := vaccine_valid_from(family, ages.get(family), dob)) is not None
        }
        drench_from = drench_age_from(dob)
        drench_done = any(
            dose.day > batch.date and protocol_drench(dose, batch.id)
            for dose in drenches.get(goat.id, [])
        )
        goats_facts[goat.id] = GoatPlanFacts(
            animal_id=goat.id,
            tag=goat.tag_number,
            facts=goat_facts,
            doses=own,
            covered=frozenset(covered.get(goat.id, ())),
            rows={item: tuple(found) for item, found in rows.items()},
            skipped=frozenset(skipped.get(goat.id, ())),
            valid_from=valid,
            drench_from=drench_from,
            drench_done=drench_done,
            pending_clostridial=tuple(sorted(asks.get(goat.id, ()), key=lambda ask: ask.due)),
            pending_drench=tuple(sorted(set(drench_due.get(goat.id, ())))),
            closed=frozenset(closed_items),
            drench_booked=min(drench_booked[goat.id]) if goat.id in drench_booked else None,
            covered_off_schedule=frozenset(covered_off.get(goat.id, ())),
        )
    return plan_batch, goats_facts, steps


def _planner_booking(task: Task) -> bool:
    """A catch-up the planner books and may move: a vaccine catch-up, or a
    planner-owned drench (``late_drench``: a goat under 2 months on day 4, an
    owed drench no step lists; never the drench of a goat that could not
    drink, which the record route books)."""
    key = task.title_key or ""
    if key == CATCH_UP_KEYS[DEWORMING]:
        return bool((task.title_args or {}).get("late_drench"))
    return key in set(CATCH_UP_KEYS.values())


async def _first_dose_ages(db: AsyncSession) -> dict[str, float | None]:
    from ..models import VaccineTemplate

    return {
        str(name): (float(age) if age is not None else None)
        for name, age in (
            await db.execute(select(VaccineTemplate.name, VaccineTemplate.first_dose_age_months))
        ).all()
    }


@dataclass(frozen=True)
class PlanResult:
    """What ensure_catch_ups wrote: the steps booked or merged, re-dated and
    closed, the vet duties added, the goat-list steps the closure rule
    settled (closed or trimmed), ``changed``: how many rows it changed (a
    booking that already matches the plan does not count), and ``barred``: how
    many goats' meat-only bars are among them."""

    plans: Mapping[int, Mapping[str, PlanItem]]
    booked: tuple[int, ...] = ()
    closed: tuple[int, ...] = ()
    vet_duties: tuple[int, ...] = ()
    settled: tuple[int, ...] = ()
    changed: int = 0
    barred: int = 0


@dataclass(frozen=True)
class DerivedSteps:
    """What ``settle_derived_steps`` wrote: the steps, how many goats' meat-only
    bars, and the batch's goats in the shed."""

    steps: tuple[int, ...]
    barred: int
    goats: list[Animal]

    @property
    def changed(self) -> int:
        return len(self.steps) + self.barred


async def settle_derived_steps(db: AsyncSession, batch: PurchaseBatch, day: date) -> DerivedSteps:
    """The batch's steps its live evidence alone decides: the goat-list steps'
    closure rule (settle_goat_list_steps) first, then the conditional drenches
    and each goat's worm counts (and her meat-only bar). No missed dose is
    planned here (``ensure_catch_ups``)."""
    from .quarantine_counts import settle_count_bars, settle_counts
    from .quarantine_drench_chains import settle_drench_chains

    await lock_quarantine(db, batch.farm_id, batch.id)
    await db.flush()
    settled = tuple(await settle_goat_list_steps(db, batch, business_day=day))
    goats = await quarantine_goats(db, batch.farm_id, batch.id)
    if not goats:
        # quarantine-v2 round B, repair 2 (IR2, IR16): no goat of the batch
        # is left to dose or count, yet a count resulted or corrected since
        # (or a change in her arrival group's story) still decides each of
        # its goats' meat-only bar (R35).
        return DerivedSteps(settled, await settle_count_bars(db, batch), goats)
    # quarantine-v2 round B, repair 1 (IR16): the derived chains, then the
    # round-A planner: the fluke drench, the arrival group's re-drench and
    # its goats' own catch-ups, the oxyclozanide flag, each goat's owed
    # worm count (and her meat-only bar).
    derived = await settle_drench_chains(db, batch, day)
    asked, barred = await settle_counts(db, batch, day)
    derived += asked
    if derived:
        settled = tuple(dict.fromkeys((*settled, *derived)))
        goats = await quarantine_goats(db, batch.farm_id, batch.id)
    return DerivedSteps(settled, barred, goats)


async def ensure_catch_ups(
    db: AsyncSession, batch: PurchaseBatch, *, business_day: date | None = None
) -> PlanResult:
    """Write the batch's plan (see the module docstring). The caller holds the
    batch's animals (a record or mark route) or has skip-locked them (the
    sweep); the batch row is locked here, then its steps. What the evidence
    decides on its own runs first (``settle_derived_steps``)."""
    farm = await db.get(Farm, batch.farm_id)
    day = business_day or today(farm.timezone if farm is not None else "Asia/Kolkata")
    derived = await settle_derived_steps(db, batch, day)
    settled, goats = derived.steps, derived.goats
    if not goats:
        return PlanResult({}, settled=settled, changed=derived.changed, barred=derived.barred)
    plan_batch, goat_facts, steps = await _batch_facts(db, batch, goats, day)
    plans = {
        animal_id: goat_dose_plan(facts, plan_batch) for animal_id, facts in goat_facts.items()
    }
    tags = {goat.id: goat.tag_number for goat in goats}
    desired: dict[tuple[str, date], dict[int, str]] = {}
    unplannable: dict[int, list[str]] = {}
    for animal_id, plan in plans.items():
        for item, entry in plan.items():
            if entry.state != PlanState.OWED:
                continue
            if entry.planned_on is not None:
                desired.setdefault((CATCH_UP_KEYS[item], entry.planned_on), {})[animal_id] = tags[
                    animal_id
                ]
            elif entry.reason == "UNPLANNABLE":
                unplannable.setdefault(animal_id, []).append(item)
    late_drench_args = {"late_drench": True}
    booked: list[int] = []
    closed: list[int] = []
    changed = derived.changed
    bookings = [
        task
        for task in steps
        if task.status == TaskStatus.PENDING.value
        and _planner_booking(task)
        and await step_untouched(db, task)
    ]
    for task in bookings:
        key = task.title_key or ""
        want = desired.get((key, task.due_date))
        named = listed_animal_ids(task) or frozenset()
        if want is not None:
            if set(want) != set(named):
                await set_step_goats(db, task, batch, sorted(want.items()))
                changed += 1
            del desired[(key, task.due_date)]
            booked.append(task.id)
            continue
        # A whole booking moving to one day with no booking there: re-date it.
        moved = [
            (target_key, target_day)
            for (target_key, target_day), goats_at in desired.items()
            if target_key == key and set(goats_at) == set(named)
        ]
        if moved and not any(
            other.title_key == key and other.due_date == moved[0][1] for other in bookings
        ):
            target_day = moved[0][1]
            task.due_date = target_day
            await set_step_goats(db, task, batch, sorted(desired.pop(moved[0]).items()))
            booked.append(task.id)
            changed += 1
            continue
        task.status = TaskStatus.SKIPPED.value
        task.skipped_by_id = None
        task.skipped_at = utcnow()
        task.skip_reason = PLAN_CLOSED_SKIP_REASON
        closed.append(task.id)
        changed += 1
    for (key, due), goats_at in sorted(desired.items()):
        extra = late_drench_args if key == CATCH_UP_KEYS[DEWORMING] else {}
        created = await add_goat_list_step(db, batch, key, due, sorted(goats_at.items()), **extra)
        if created is not None:
            booked.append(created.id)
            changed += 1
    vet = await _unplanned_dose_vet_duties(db, batch, unplannable, tags, plan_batch, day)
    changed += len(vet)
    await db.flush()
    return PlanResult(
        plans, tuple(booked), tuple(closed), tuple(vet), settled, changed, derived.barred
    )


async def _doses_decided(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int]
) -> dict[int, set[str]]:
    """{goat: the programmes of an unplanned-dose duty a person answered}."""
    if not animal_ids:
        return {}
    found: dict[int, set[str]] = {}
    for animal_id, args in (
        await db.execute(
            select(Task.animal_id, Task.title_args).where(
                Task.farm_id == farm_id,
                Task.animal_id.in_(animal_ids),
                Task.title_key == UNPLANNED_DOSE_VET_KEY,
                or_(Task.completed_by_id.is_not(None), Task.skipped_by_id.is_not(None)),
                Task.status != TaskStatus.PENDING.value,
            )
        )
    ).all():
        named = (args or {}).get("programmes")
        if isinstance(named, list):
            found.setdefault(int(animal_id or 0), set()).update(str(item) for item in named)
    return found


async def _unplanned_dose_vet_duties(
    db: AsyncSession,
    batch: PurchaseBatch,
    unplannable: Mapping[int, Sequence[str]],
    tags: Mapping[int, str],
    plan_batch: BatchPlanFacts,
    day: date,
) -> list[int]:
    """One vet duty per goat with a dose no handling day can give (R25 (2)):
    a HEALTH_CHECK on the goat for the VET role, never a batch link. A goat's
    PENDING duty names every such programme: one that becomes unplannable
    later (repair 1: each day-11 step's record decides its own) is added to
    it. What the vet's Done, or the owner's skip, of an earlier one named is
    decided, never asked again (repair 5, IR34). Returns the duties created or
    widened."""
    created: list[int] = []
    decided = await _doses_decided(db, batch.farm_id, sorted(unplannable))
    for animal_id, owed in sorted(unplannable.items()):
        items = [item for item in owed if item not in decided.get(animal_id, set())]
        if not items:
            continue
        tag = tags[animal_id][:_TAG_MAX]
        existing = (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == batch.farm_id,
                    Task.animal_id == animal_id,
                    Task.title_key == UNPLANNED_DOSE_VET_KEY,
                    Task.status == TaskStatus.PENDING.value,
                )
                .order_by(Task.id)
                .limit(1)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if existing is not None:
            named = [
                str(name)
                for name in (existing.title_args or {}).get("programmes", [])
                if isinstance(name, str)
            ]
            widened = sorted({*named, *items})
            if widened != sorted(named):
                existing.title_args = {**(existing.title_args or {}), "programmes": widened}
                existing.title = UNPLANNED_DOSE_VET_TITLE.format(
                    tag=tag, programmes=", ".join(widened), last=plan_batch.horizon.isoformat()
                )[:MAX_TASK_TITLE_LENGTH]
                created.append(existing.id)
            continue
        programmes = sorted(set(items))
        title = UNPLANNED_DOSE_VET_TITLE.format(
            tag=tag, programmes=", ".join(programmes), last=plan_batch.horizon.isoformat()
        )[:MAX_TASK_TITLE_LENGTH]
        task = await _add_task(
            db,
            batch.farm_id,
            title,
            day,
            TaskCategory.HEALTH_CHECK,
            animal_id=animal_id,
            title_key=UNPLANNED_DOSE_VET_KEY,
            title_args={
                "tag": tag,
                "programmes": programmes,
                "batch_id": batch.id,
                "last_date": plan_batch.horizon.isoformat(),
                "due_date": day.isoformat(),
            },
        )
        await db.flush()
        created.append(task.id)
    return created


async def refresh_quarantine_plans(db: AsyncSession, farm_id: int, business_day: date) -> int:
    """One sweep of the farm's quarantine (services/quarantine_settle, which
    plans every batch in the shed by ``ensure_catch_ups``): how many duties it
    booked, closed or changed. A batch a writer holds waits for the next."""
    from .quarantine_settle import settle_quarantine

    return (await settle_quarantine(db, farm_id, day=business_day, sweep=True)).total


__all__ = [
    "CATCH_UP_KEYS",
    "ET_FOLLOW_UP_KEY",
    "GUARD_REASONS",
    "PLAN_CLOSED_SKIP_REASON",
    "UNPLANNED_DOSE_VET_KEY",
    "BatchPlanFacts",
    "DerivedSteps",
    "GoatPlanFacts",
    "PlanItem",
    "PlanResult",
    "PlanState",
    "RowFacts",
    "ensure_catch_ups",
    "et_follow_up_item",
    "goat_dose_plan",
    "project",
    "refresh_quarantine_plans",
    "settle_derived_steps",
]
