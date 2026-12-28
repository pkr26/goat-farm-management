"""Computed domain logic (shared by routes, tests, and later phases)."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, TypedDict

from ..characters import FORBIDDEN_TEXT_CHARS
from .constants import (
    MAX_TASK_TITLE_LENGTH,
    QUARANTINE_RELEASE_MALES_TITLE_KEY,
    QUARANTINE_RELEASE_TITLE_KEY,
    QUARANTINE_REST_TITLE_KEY,
)
from .enums import BreedingOutcome, Bucket, PurchasePurpose, ServiceOrigin, TaskCategory
from .species import GOAT_PROFILE

if TYPE_CHECKING:
    from sqlalchemy.sql.elements import ColumnElement

    from .breeding import BreedingRecord
    from .purchases import PurchaseBatch


def expected_kidding_date(breeding_date: date) -> date:
    """Expected kidding date."""
    return breeding_date + timedelta(days=GOAT_PROFILE.gestation_days)


def planned_ultrasound_date(breeding_date: date) -> date:
    """Planned pregnancy-check date after a service (ultrasound / PD)."""
    return breeding_date + timedelta(days=GOAT_PROFILE.pregnancy_check_after_service_days)


# A service counts as a conception once an ultrasound confirmed it, even if
# the pregnancy was later lost: ``mark_aborted`` returns early unless the
# record is already CONFIRMED_PREGNANT, so every ABORTED row *did* conceive.
# Pregnancy loss stays a separate fact (loss_date/loss_cause). Counting an
# abortion as a failure to conceive let an ordinary sale of a pregnant doe —
# which auto-aborts her pregnancy — retroactively rewrite this KPI.
CONCEIVED_OUTCOMES = frozenset(
    {BreedingOutcome.CONFIRMED_PREGNANT.value, BreedingOutcome.ABORTED.value}
)
ASSESSED_OUTCOMES = frozenset(
    {
        BreedingOutcome.CONFIRMED_PREGNANT.value,
        BreedingOutcome.ABORTED.value,
        BreedingOutcome.FAILED.value,
    }
)


def is_herd_recorded_service(record: BreedingRecord) -> bool:
    """A service the farm observed: a herd service with its real date.

    breeding-01: a pregnancy recorded from an off-farm (EXTERNAL) service or
    from an estimated service date is created already confirmed. Counting it
    would credit the herd with a conception it never attempted, and its date
    is a guess, so it stays out of the conception and first-cycle KPIs, the
    buck's open-service count, the simulation calibration and the
    purchase-date chronology. Its kidding, parity and litter count as usual.
    An unsaved row (no column defaults applied yet) reads as a herd service.
    """
    return record.service_origin != ServiceOrigin.EXTERNAL.value and not (
        record.service_date_estimated
    )


def herd_recorded_service_clause() -> ColumnElement[bool]:
    """SQL twin of :func:`is_herd_recorded_service`."""
    from sqlalchemy import and_

    from .breeding import BreedingRecord

    return and_(
        BreedingRecord.service_origin == ServiceOrigin.HERD.value,
        BreedingRecord.service_date_estimated.is_(False),
    )


def conception_rate(records: Iterable[BreedingRecord]) -> float | None:
    """Conceived / assessed breedings. Percent or ``None`` when none were assessed.

    ``GET /api/dashboard/reports`` computes the same metric in SQL from
    ``CONCEIVED_OUTCOMES`` over herd-recorded services
    (``herd_recorded_service_clause``); the two implementations must never
    drift.
    """
    completed = [
        r for r in records if r.outcome in ASSESSED_OUTCOMES and is_herd_recorded_service(r)
    ]
    if not completed:
        return None
    conceived = sum(1 for r in completed if r.outcome in CONCEIVED_OUTCOMES)
    return round(100.0 * conceived / len(completed), 1)


# ---------------------------------------------------------------------------
# Quarantine protocol v2 (quarantine-v2, the owner's research register of 18
# December 2026: H08-QUARANTINE, Q7, Q14, Q18, H06-PARTIAL, as amended by the
# decided owner decisions of 22 December 2026, OD-18 among them). The v1
# 45-day table is gone (greenfield: no batch was ever in quarantine on v1), so
# there is no protocol-version column: every purchase batch follows this one.
#
# QUARANTINE_STEPS is the only source of the protocol's days, keys, scopes and
# close paths (I1). Day N of a SCHEDULED step is due on its start + N - 1:
# days 1-3 count from the purchase date, day 4 and later from the batch's
# protocol anchor (``protocol_anchor_date``, the cycle's when a late load
# joins it; the purchase date when unset). CONDITIONAL steps are created by a
# result (the fluke drench, the re-drench) and GOAT_LIST steps by the
# catch-up planner (services/quarantine_plan) for the goats their
# ``title_args.animal_ids`` name: a catch-up dose, a drench a goat could not
# drink for, the follow-up of a one-vaccine ET + TT record. Every step is a
# protocol step (services._common._add_protocol_task links it to its batch).
#
# Several steps may share one day (day 1 carries the arrival check, the
# pooled dung sample and the rest; day 4 the drench and ET + TT dose 1; day
# 11 PPR, goat pox and FMD dose 1): everything downstream keys on the step,
# never on the day alone.
# ---------------------------------------------------------------------------
# The earliest release day (OD-18: day 45 stays the earliest release).
QUARANTINE_RELEASE_DAY = 45
# OD-18 sections 1, 3.7 and 4: the handling days a catch-up dose may fall on
# (day 30 is the vet visit's), then every QUARANTINE_LATER_HANDLING_DAYS after
# the last one. Day 45, the release day, is never one: no goat is vaccinated
# on the day she leaves (OD-18 3.3).
QUARANTINE_HANDLING_DAYS: tuple[int, ...] = (11, 18, 25, 30, 32, 39, 53)
QUARANTINE_LATER_HANDLING_DAYS = 7
# OD-3 via OD-2 (sexes apart): intact males 4 months or older are penned apart
# from females 3 months or older for the whole quarantine.
QUARANTINE_MALE_SEPARATION_AGE_MONTHS = 4
QUARANTINE_FEMALE_SEPARATION_AGE_MONTHS = 3
# Design 4 (f), OD-2 evidence (conception at 3-5 months): a bought female 3
# months or older (or of unknown age) may be in kid from her purchase.
BOUGHT_FEMALE_POSSIBLE_PREGNANCY_MIN_AGE_MONTHS = 3
# R16: a goat's post-drench count is taken 14 or more days after her drench.
POST_DRENCH_COUNT_DAYS = 14
# R53: a late load may move the protocol anchor up to 3 days after the
# purchase date (ck_purchase_batches_protocol_anchor).
LATE_LOAD_MAX_SHIFT_DAYS = 3
# R7, H07-VALUES (deworming from 2 months): a bought goat under 2 months is
# not on the quarantine drench; she gets it on the first handling day after
# she turns 2 months if that is by day 25.
QUARANTINE_DRENCH_MIN_AGE_MONTHS = 2
QUARANTINE_LATE_DRENCH_LAST_DAY = 25
# R12 (3): a bought kid under 2 months whose dam's ET status is unknown gets
# ET from 7 days old, as the litter's early ET (register Q6).
BOUGHT_KID_ET_MIN_AGE_DAYS = 7
BOUGHT_KID_ET_MAX_AGE_MONTHS = 2
# R27: a bought goat below a protocol vaccine's valid first-dose age is owed
# it in quarantine only when she reaches that age by this day; later, the
# kids' course gives it after release.
QUARANTINE_LAST_AGE_DAY = 39
# R25 (2): the catch-up planner walks no further than the release day plus
# this many days, and stops at a guard (services/quarantine_plan).
PLAN_HORIZON_DAYS = 60
# lock_batch_protocol and the batch read are bounded: a batch's protocol is
# its scheduled steps plus the conditional and goat-list steps work creates
# (one per programme and handling day at most), well under this.
MAX_PROTOCOL_ROWS = 300


class QuarantineStepKind(StrEnum):
    SCHEDULED = "SCHEDULED"
    CONDITIONAL = "CONDITIONAL"
    GOAT_LIST = "GOAT_LIST"


class QuarantineStepScope(StrEnum):
    """Which goats a step lists (services/quarantine_steps.batch_duty_list):
    BATCH, the batch's goats in QUARANTINE; GOATS, those of its
    ``title_args.animal_ids`` still there; COHORT, the batch (the day-30 vet
    visit; the ward cycle's cohort from round C); FMD_BOOSTER_DUE,
    ET_BOOSTER_DUE and HS_BOOSTER_DUE, the batch's goats whose course is due
    its booster (R12, R21, R23)."""

    BATCH = "BATCH"
    GOATS = "GOATS"
    COHORT = "COHORT"
    FMD_BOOSTER_DUE = "FMD_BOOSTER_DUE"
    ET_BOOSTER_DUE = "ET_BOOSTER_DUE"
    HS_BOOSTER_DUE = "HS_BOOSTER_DUE"


class QuarantineStepClose(StrEnum):
    """How a step is closed: DONE, the duty's Done; HEALTH_RECORD, the linked
    batch VACCINE or DEWORMING record (requires_form). The arrival, samples,
    check, release and clean-out forms come with their rounds."""

    DONE = "DONE"
    HEALTH_RECORD = "HEALTH_RECORD"


# What enables an optional step: HS where the farm's HS programme is on
# (``PurchaseBatch.hs_in_protocol``, set at purchase; Q7, OD-20).
HS_STEP_SWITCH = "HS"
# Who the day-30 vet visit is for (R19): a batch holding females, or bought
# as breeding sires. An all-male fattening batch gets none.
FEMALES_OR_SIRES = "FEMALES_OR_SIRES"


@dataclass(frozen=True)
class QuarantineStep:
    """One step of quarantine protocol v2.

    ``day``: a SCHEDULED step's protocol day (None for a CONDITIONAL or
    GOAT_LIST step, which work dates). ``keeps_listed``: the step keeps a
    goat dosed with its programme since arrival on its list and marks her
    (the drenches, Q18; the ET + TT steps, whose ET-only doses gave no
    tetanus); every other vaccine step leaves her out as already dosed
    (hfu-17). ``booster_of``: the course whose booster the step gives (its
    list keeps the goats due it: BOOSTER_NOT_DUE, COURSE_COMPLETE).
    ``enabled_by``: the switch a step needs (HS_STEP_SWITCH); ``only_for``:
    the batches a scheduled step is for (FEMALES_OR_SIRES)."""

    day: int | None
    category: TaskCategory
    title_key: str
    title: str
    kind: QuarantineStepKind
    scope: QuarantineStepScope
    keeps_listed: bool = False
    close: QuarantineStepClose = QuarantineStepClose.DONE
    enabled_by: str | None = None
    only_for: str | None = None
    booster_of: str | None = None


_SCHEDULED = QuarantineStepKind.SCHEDULED
_CONDITIONAL = QuarantineStepKind.CONDITIONAL
_GOAT_LIST = QuarantineStepKind.GOAT_LIST
_BATCH = QuarantineStepScope.BATCH
_GOATS = QuarantineStepScope.GOATS
_RECORD = QuarantineStepClose.HEALTH_RECORD

# The arrival duty's rider after a journey over 6 hours in April-June (R66:
# 'vet to check at day 4 and day 11'; title_args.long_hot_journey).
QUARANTINE_LONG_JOURNEY_HOURS = 6
QUARANTINE_HOT_MONTHS: frozenset[int] = frozenset({4, 5, 6})
_LONG_HOT_JOURNEY_RIDER = " — hot journey: vet on days 4 and 11"

# The goat-list steps' fixed phrases (services/health protocol_phrase_of reads
# them as fixed phrases, so a tag naming a disease never decides the step's
# programme). Each title is "<phrase>: <tags>".
QUARANTINE_DRENCH_CATCH_UP_TITLE = (
    "Quarantine drench catch-up (the four drugs by each goat's weight, by mouth)"
)
QUARANTINE_CATCH_UP_PPR_TITLE = "PPR catch-up in quarantine (live, 1 ml under the skin)"
QUARANTINE_CATCH_UP_GOAT_POX_TITLE = (
    "Goat Pox catch-up in quarantine (live, 1 ml under the skin, other side of the neck)"
)
QUARANTINE_CATCH_UP_FMD_TITLE = "FMD dose 1 catch-up in quarantine (1 ml deep in the neck muscle)"
QUARANTINE_CATCH_UP_FMD_BOOSTER_TITLE = (
    "FMD booster catch-up in quarantine (1 ml deep in the neck muscle)"
)
QUARANTINE_CATCH_UP_ET_TITLE = "ET + TT dose 1 catch-up in quarantine (2 ml under the skin)"
QUARANTINE_CATCH_UP_ET_BOOSTER_TITLE = (
    "ET + TT booster catch-up in quarantine (2 ml under the skin)"
)
QUARANTINE_CATCH_UP_HS_TITLE = "HS catch-up in quarantine (1 ml under the skin)"
# H06-PARTIAL in quarantine (R24): the missing half of a one-vaccine ET + TT
# record. Each names its one vaccine only.
QUARANTINE_TT_FOLLOW_UP_TITLE = (
    "Tetanus (TT) follow-up in quarantine (her last dose had no tetanus)"
)
QUARANTINE_ET_FOLLOW_UP_TITLE = "ET follow-up in quarantine (her last dose had no ET)"

QUARANTINE_STEPS: tuple[QuarantineStep, ...] = (
    QuarantineStep(
        1,
        TaskCategory.QUARANTINE,
        "quarantine_arrival_inspection",
        "Day 1: after rest in shade with water: temperature, weight, FAMACHA, body score and "
        "teeth of every goat; skin, mouth, lumps, feet; footbath",
        _SCHEDULED,
        _BATCH,
    ),
    QuarantineStep(
        1,
        TaskCategory.QUARANTINE,
        "quarantine_dung_sample",
        "Day 1: before any drench, one pooled dung sample from 10 goats (every goat if fewer; "
        "note the tags) for worm, fluke and coccidia eggs; quarantine dung goes to its own heap",
        _SCHEDULED,
        _BATCH,
    ),
    QuarantineStep(
        1,
        TaskCategory.QUARANTINE,
        QUARANTINE_REST_TITLE_KEY,
        "Days 1–3: rest — stover to appetite, electrolyte or jaggery water; feed what the "
        "feeding plan shows",
        _SCHEDULED,
        _BATCH,
    ),
    QuarantineStep(
        4,
        TaskCategory.DEWORMING,
        "quarantine_deworm",
        "Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, "
        "never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel",
        _SCHEDULED,
        _BATCH,
        keeps_listed=True,
        close=_RECORD,
    ),
    QuarantineStep(
        4,
        TaskCategory.VACCINE,
        "quarantine_et_dose1",
        "Day 4: ET + TT dose 1, 2 ml under the skin of the neck, in the same handling as the "
        "drench",
        _SCHEDULED,
        _BATCH,
        keeps_listed=True,
        close=_RECORD,
    ),
    QuarantineStep(
        5,
        TaskCategory.QUARANTINE,
        "quarantine_liver_tonic",
        "Days 5–9: liver tonic in water + Vitamin AD3E injection",
        _SCHEDULED,
        _BATCH,
    ),
    QuarantineStep(
        11,
        TaskCategory.VACCINE,
        "quarantine_ppr_vaccine",
        "Day 11: PPR vaccine (live), 1 ml under the skin, for the goats listed — fitness check "
        "first; the vet supervises",
        _SCHEDULED,
        _BATCH,
        close=_RECORD,
    ),
    QuarantineStep(
        11,
        TaskCategory.VACCINE,
        "quarantine_goat_pox_vaccine",
        "Day 11: Goat Pox vaccine (live), 1 ml under the skin on the other side of the neck, "
        "for the goats listed: males and females under 3 months",
        _SCHEDULED,
        _BATCH,
        close=_RECORD,
    ),
    QuarantineStep(
        11,
        TaskCategory.VACCINE,
        "quarantine_fmd_vaccine",
        "Day 11: FMD dose 1 (killed), 1 ml deep in the neck muscle, for the goats listed — only "
        "a fever or a sick goat waits",
        _SCHEDULED,
        _BATCH,
        close=_RECORD,
    ),
    QuarantineStep(
        18,
        TaskCategory.QUARANTINE,
        "quarantine_dung_counts",
        "Day 18: a dung sample from each goat drenched 14 or more days ago, in her own numbered "
        "pot, to the lab for a worm egg count",
        _SCHEDULED,
        _BATCH,
    ),
    QuarantineStep(
        18,
        TaskCategory.VACCINE,
        "quarantine_hs_vaccine",
        "Day 18: HS dose 1 (killed), 1 ml under the skin, for the goats listed",
        _SCHEDULED,
        _BATCH,
        close=_RECORD,
        enabled_by=HS_STEP_SWITCH,
    ),
    QuarantineStep(
        25,
        TaskCategory.VACCINE,
        "quarantine_et_booster",
        "Day 25: ET + TT booster, 2 ml under the skin, for the goats listed (their first dose "
        "is 14 or more days old)",
        _SCHEDULED,
        QuarantineStepScope.ET_BOOSTER_DUE,
        keeps_listed=True,
        close=_RECORD,
        booster_of="Enterotoxaemia (ET)",
    ),
    QuarantineStep(
        30,
        TaskCategory.QUARANTINE,
        "quarantine_vet_visit",
        "Day 30: vet visit — brucellosis blood test of every female 6 months+ and breeding "
        "male; scan every female 3 months+; eyelid and body score; check the males are still "
        "penned apart",
        _SCHEDULED,
        QuarantineStepScope.COHORT,
        only_for=FEMALES_OR_SIRES,
    ),
    QuarantineStep(
        39,
        TaskCategory.VACCINE,
        "quarantine_fmd_booster",
        "Day 39: FMD booster, 1 ml deep in the neck muscle, for the goats listed (their first "
        "dose is 21 or more days old)",
        _SCHEDULED,
        QuarantineStepScope.FMD_BOOSTER_DUE,
        close=_RECORD,
        booster_of="FMD",
    ),
    QuarantineStep(
        39,
        TaskCategory.VACCINE,
        "quarantine_hs_booster",
        "Day 39: HS dose 2 (killed), 1 ml under the skin, for the goats listed",
        _SCHEDULED,
        QuarantineStepScope.HS_BOOSTER_DUE,
        close=_RECORD,
        enabled_by=HS_STEP_SWITCH,
        booster_of="Haemorrhagic Septicaemia (HS)",
    ),
    QuarantineStep(
        QUARANTINE_RELEASE_DAY,
        TaskCategory.BUCKET_MOVE,
        QUARANTINE_RELEASE_TITLE_KEY,
        "Day 45: 10% zinc sulfate footbath → release to FOUNDATION",
        _SCHEDULED,
        _BATCH,
    ),
    # Created by a result (round B's hooks; services/quarantine_steps
    # add_conditional_step): their drench days move the catch-ups booked on
    # them or the 6 days after (R25 (3)).
    QuarantineStep(
        None,
        TaskCategory.DEWORMING,
        "quarantine_fluke_drench",
        "Fluke drench: triclabendazole by mouth, by each goat's own weight, for the goats "
        "listed — no vaccine today",
        _CONDITIONAL,
        _BATCH,
        keeps_listed=True,
        close=_RECORD,
    ),
    QuarantineStep(
        None,
        TaskCategory.DEWORMING,
        "quarantine_redrench",
        "Re-drench after a failed worm count: the four drugs again by each goat's own weight, "
        "one after another (oral moxidectin for ivermectin if you have it)",
        _CONDITIONAL,
        _BATCH,
        keeps_listed=True,
        close=_RECORD,
    ),
    # Created by the catch-up planner and the record route (goat lists).
    QuarantineStep(
        None,
        TaskCategory.DEWORMING,
        "quarantine_drench_catch_up",
        QUARANTINE_DRENCH_CATCH_UP_TITLE,
        _GOAT_LIST,
        _GOATS,
        keeps_listed=True,
        close=_RECORD,
    ),
    QuarantineStep(
        None,
        TaskCategory.VACCINE,
        "quarantine_catch_up_ppr",
        QUARANTINE_CATCH_UP_PPR_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_RECORD,
    ),
    QuarantineStep(
        None,
        TaskCategory.VACCINE,
        "quarantine_catch_up_goat_pox",
        QUARANTINE_CATCH_UP_GOAT_POX_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_RECORD,
    ),
    QuarantineStep(
        None,
        TaskCategory.VACCINE,
        "quarantine_catch_up_fmd",
        QUARANTINE_CATCH_UP_FMD_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_RECORD,
    ),
    QuarantineStep(
        None,
        TaskCategory.VACCINE,
        "quarantine_catch_up_fmd_booster",
        QUARANTINE_CATCH_UP_FMD_BOOSTER_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_RECORD,
        booster_of="FMD",
    ),
    QuarantineStep(
        None,
        TaskCategory.VACCINE,
        "quarantine_catch_up_et",
        QUARANTINE_CATCH_UP_ET_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_RECORD,
    ),
    QuarantineStep(
        None,
        TaskCategory.VACCINE,
        "quarantine_catch_up_et_booster",
        QUARANTINE_CATCH_UP_ET_BOOSTER_TITLE,
        _GOAT_LIST,
        _GOATS,
        keeps_listed=True,
        close=_RECORD,
        booster_of="Enterotoxaemia (ET)",
    ),
    QuarantineStep(
        None,
        TaskCategory.VACCINE,
        "quarantine_catch_up_hs",
        QUARANTINE_CATCH_UP_HS_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_RECORD,
        enabled_by=HS_STEP_SWITCH,
    ),
    QuarantineStep(
        None,
        TaskCategory.VACCINE,
        "quarantine_tt_follow_up",
        QUARANTINE_TT_FOLLOW_UP_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_RECORD,
    ),
    QuarantineStep(
        None,
        TaskCategory.VACCINE,
        "quarantine_et_follow_up",
        QUARANTINE_ET_FOLLOW_UP_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_RECORD,
    ),
)
# The steps that give a live vaccine (PPR, Goat Pox): a 'Not fit today' mark
# made on one makes a later batch mark a re-check (R25 (4); tests tie this to
# the title rule).
LIVE_VACCINE_STEP_KEYS: frozenset[str] = frozenset(
    {
        "quarantine_ppr_vaccine",
        "quarantine_goat_pox_vaccine",
        "quarantine_catch_up_ppr",
        "quarantine_catch_up_goat_pox",
    }
)
# quarantine-v2 round A, repair 1 (INV5; H06-PARTIAL, R24 (4)): the steps the
# one deferral rule never counts as an FMD-spacing ask. A quarantine tetanus
# follow-up may stay open until the release closes it (TT waiting for stock),
# and the register holds FMD for an ET-containing dose only (CAL-FMD (3)
# gap-fill 'given or listed for an ET-containing dose within 7 days'; OD-18 row
# 8 'FMD never within 7 days of an ET dose'), so an open tetanus follow-up
# never keeps FMD from the batch. A given tetanus dose still holds FMD 7 days
# (the rule's dose variant).
FMD_SPACING_EXEMPT_STEP_KEYS: frozenset[str] = frozenset({"quarantine_tt_follow_up"})
# The quarantine drench's day (R7) and the last day a late drench of a goat
# that turns 2 months in quarantine is given in it (QUARANTINE_LATE_DRENCH_LAST_DAY).
QUARANTINE_DRENCH_DAY = 4
QUARANTINE_STEP_BY_KEY: Mapping[str, QuarantineStep] = MappingProxyType(
    {step.title_key: step for step in QUARANTINE_STEPS}
)
# The goat-list steps' fixed phrases, longest first (none is a prefix of
# another; services/health protocol_phrase_of).
QUARANTINE_GOAT_LIST_PHRASES: tuple[str, ...] = tuple(
    sorted(
        (step.title for step in QUARANTINE_STEPS if step.kind == QuarantineStepKind.GOAT_LIST),
        key=len,
        reverse=True,
    )
)

# The scheduled steps every batch gets with no switch, as (offset, category,
# key, English title) and the historical 3-tuple (offset, category, title):
# the simulation's quarantine duties (simulation/daily_ops, R87).
_QUARANTINE_PROTOCOL: list[tuple[int, TaskCategory, str, str]] = [
    (step.day, step.category, step.title_key, step.title)
    for step in QUARANTINE_STEPS
    if step.kind == QuarantineStepKind.SCHEDULED
    and step.day is not None
    and step.enabled_by is None
]

QUARANTINE_PROTOCOL = [
    (offset, category, title) for offset, category, _title_key, title in _QUARANTINE_PROTOCOL
]

# Protocol steps created only by work (a result, the catch-up planner, a
# one-vaccine record): never at purchase. They are protocol steps, so they
# carry the batch link too.
QUARANTINE_CONDITIONAL_TITLE_KEYS: frozenset[str] = frozenset(
    step.title_key for step in QUARANTINE_STEPS if step.kind != QuarantineStepKind.SCHEDULED
)

# The title keys of a purchase batch's quarantine protocol (medicine-fu-01
# repair): the only generated duties services._common._add_protocol_task
# links to their batch (Task.purchase_batch_id), the link the day-45 release,
# the occupied-batch skip guard, batch_protocol_state and the protocol
# closure read as "a step of this protocol". A duty that is about a batch but
# not a step of its protocol names the batch in its title_args instead
# (hfu-02's catch-up round, medicine-fu-01's tick recheck and re-treat, the
# vet's look at a goat that cannot drink). Every step key belongs here, and in
# the frontend's BATCH_DUTY_KEYS (tests/test_task_batch_link_writers.py, RB09,
# ties them).
QUARANTINE_PROTOCOL_TITLE_KEYS: frozenset[str] = frozenset(
    step.title_key for step in QUARANTINE_STEPS
) | {QUARANTINE_RELEASE_MALES_TITLE_KEY}

# The release duty's text before its pens (animals-01-fu). The pens follow
# from quarantine_release_phrase; a legacy title keeps whatever prefix it has.
_RELEASE_STEP = "Day 45: 10% zinc sulfate footbath → "


def quarantine_release_bucket(sex: str | None) -> str:
    """The pen the day-45 release moves a bought animal to, by sex.

    animals-01 / UI decision 7: a bought male goes to MALE_KIDS, never into
    FOUNDATION's 6-7-month doelings (Osmanabadi bucks reach puberty at about
    6.5 months); a planned breeding buck goes on to BREEDING from there by
    hand. Every other animal goes to FOUNDATION. (breeding-01 places a doe
    bought in kid by gestation day and a dam that kidded in quarantine in
    RECOVERY; services.tasks applies those first.)
    """
    return Bucket.MALE_KIDS.value if sex == "M" else Bucket.FOUNDATION.value


def quarantine_release_destinations(sexes: Iterable[str | None]) -> list[str]:
    """The sorted pens a release sends these animals to by sex (animals-01-fu)."""
    return sorted({quarantine_release_bucket(sex) for sex in sexes})


# animals-fu-01: the pens the release's sex rule uses. The duty's main text
# names these by sex; any animal placed elsewhere (a doe bought in kid by
# gestation day, a dam that kidded in quarantine and her kids in RECOVERY, an
# orphaned doeling in FEMALE_KIDS) is named on its own as an exception.
RELEASE_BY_SEX_PENS = frozenset({Bucket.FOUNDATION.value, Bucket.MALE_KIDS.value})
# title_args a release duty's pens are carried in (animals-01-fu, animals-fu-01).
QUARANTINE_RELEASE_DISPLAY_ARGS = ("destinations", "exceptions")


class QuarantineReleaseException(TypedDict):
    """One animal the release puts outside the pens its main text names."""

    tag: str
    bucket: str


class QuarantineReleaseDisplay(TypedDict):
    """What a day-45 release duty tells the crew (animals-fu-01).

    ``destinations`` are the pens its main text names: FOUNDATION and/or
    MALE_KIDS when any animal goes there by sex ("release to FOUNDATION",
    "females to FOUNDATION, males to MALE_KIDS"), otherwise the one pen most
    of the batch goes to (a batch of one doe bought in kid reads "release to
    PREGNANCY_LATE"). ``exceptions`` name, by ear tag, every other animal and
    its pen, in tag order. Every one: the tablet and the batch page render
    the duty from these, and a goat they do not name is penned by the main
    text while her records and feed line go to her own pen. The batch bounds
    the list (MAX_BATCH_COUNT bought goats and the kids born to them in
    quarantine); only the English title, a MAX_TASK_TITLE_LENGTH column,
    counts the ones it has no room for (quarantine_release_title).
    """

    destinations: list[str]
    exceptions: list[QuarantineReleaseException]


def quarantine_release_display(
    placements: Iterable[tuple[str, str]],
) -> QuarantineReleaseDisplay | None:
    """The pens and exceptions of a release moving these (tag, pen) pairs.

    None when the release moves nobody (nobody left in quarantine).
    """
    placed = sorted(set(placements))
    if not placed:
        return None
    by_sex = sorted({pen for _tag, pen in placed if pen in RELEASE_BY_SEX_PENS})
    if by_sex:
        destinations = by_sex
    else:
        counts: dict[str, int] = {}
        for _tag, pen in placed:
            counts[pen] = counts.get(pen, 0) + 1
        destinations = [min(counts, key=lambda pen: (-counts[pen], pen))]
    exceptions: list[QuarantineReleaseException] = [
        {"tag": tag, "bucket": pen} for tag, pen in placed if pen not in destinations
    ]
    return {"destinations": destinations, "exceptions": exceptions}


def quarantine_release_args(
    title_args: dict[str, object], display: QuarantineReleaseDisplay
) -> dict[str, object]:
    """``title_args`` carrying ``display``: destinations always, exceptions
    (every one) only when there are any (a release with none keeps the
    animals-01-fu shape)."""
    args = {
        name: value
        for name, value in title_args.items()
        if name not in QUARANTINE_RELEASE_DISPLAY_ARGS
    }
    args["destinations"] = list(display["destinations"])
    if display["exceptions"]:
        args["exceptions"] = [dict(item) for item in display["exceptions"]]
    return args


def quarantine_release_phrase(destinations: Iterable[str]) -> str:
    """The release duty's English text for its pens.

    One pen reads "release to <PEN>"; FOUNDATION and MALE_KIDS together
    read "females to FOUNDATION, males to MALE_KIDS". No pens (nobody left
    in quarantine) keeps the legacy FOUNDATION text.
    """
    pens = sorted(set(destinations))
    female_pen, male_pen = Bucket.FOUNDATION.value, Bucket.MALE_KIDS.value
    if pens == [female_pen, male_pen]:
        return f"{_RELEASE_STEP}females to {female_pen}, males to {male_pen}"
    if len(pens) == 1:
        return f"{_RELEASE_STEP}release to {pens[0]}"
    return f"{_RELEASE_STEP}release to {female_pen}"


def _release_exceptions_clause(items: list[str], more: int) -> str:
    """'; except: G-7 -> DELIVERY, +3 more' (empty when there is nothing)."""
    parts = [*items, *([f"+{more} more"] if more > 0 else [])]
    return f"; except: {', '.join(parts)}" if parts else ""


def quarantine_release_step(title: str) -> str:
    """``title`` up to its day-45 release step, without the pens it names.

    The pens are display, not the duty's identity: the read path names them
    from the batch's quarantined animals, a male batch's duty is generated
    naming MALE_KIDS, and a pending duty generated before release by sex
    (keyed, or keyless from before b7c1d5e9f3a2) still names FOUNDATION.
    A title without the day-45 step is returned unchanged.
    """
    start = title.find(_RELEASE_STEP)
    return title if start < 0 else title[: start + len(_RELEASE_STEP)]


def quarantine_release_title(
    title: str,
    destinations: Iterable[str],
    *,
    batch_id: int,
    exceptions: Iterable[QuarantineReleaseException] = (),
) -> str:
    """``title`` with its day-45 text naming ``destinations``, then its
    exceptions ("; except: G-7 -> DELIVERY, G-9 -> RECOVERY").

    The batch prefix the title carries ("[Batch #12] ", or a legacy
    "[<supplier> #12] ") is kept while the whole title fits the column
    (MAX_TASK_TITLE_LENGTH). A legacy supplier prefix that would push it
    over is replaced by "[Batch #<batch_id>] " (animals-fu-01); exceptions
    that still do not fit are counted ("+3 more"), never cut mid-tag. Only
    this English text is bounded: title_args name every exception, so the
    tablet and the batch page still name the goats it counts. A title
    without the day-45 text is not a protocol title this code wrote, so it
    is returned unchanged.
    """
    start = title.find(_RELEASE_STEP)
    if start < 0:
        return title
    phrase = quarantine_release_phrase(destinations)
    items = [f"{item['tag']} -> {item['bucket']}" for item in exceptions]
    prefix = title[:start]
    rewritten = f"{prefix}{phrase}{_release_exceptions_clause(items, 0)}"
    if len(rewritten) <= MAX_TASK_TITLE_LENGTH:
        return rewritten
    batch_prefix = f"[Batch #{batch_id}] "
    if len(batch_prefix) < len(prefix):
        prefix = batch_prefix
    # The most leading items that fit with "+N more" for the rest, measured
    # without building each candidate (a batch can place hundreds elsewhere).
    head = len(prefix) + len(phrase)
    widths = [0]
    for item in items:
        widths.append(widths[-1] + len(item))
    for shown in range(len(items), -1, -1):
        rest = len(items) - shown
        parts = shown + (1 if rest else 0)
        clause = (
            len("; except: ")
            + widths[shown]
            + (len(f"+{rest} more") if rest else 0)
            + len(", ") * max(0, parts - 1)
            if parts
            else 0
        )
        if head + clause <= MAX_TASK_TITLE_LENGTH:
            return f"{prefix}{phrase}{_release_exceptions_clause(items[:shown], rest)}"
    # Unreachable for a title this code wrote: the batch prefix, the longest
    # phrase and "; except: +N more" fit well within the column.
    return title


class QuarantineTaskSpec(TypedDict):
    """One auto-generated quarantine task."""

    due_date: date
    category: str
    title: str
    # Localization contract (see Task.title_key / title_args).
    title_key: str
    title_args: dict[str, object]


def no_control_characters(value: str) -> str:
    """Reject control characters in identifier fields (tags, names).

    ``PostgresText`` whitelists ``\\t\\n\\r`` because narrative fields
    legitimately carry multi-line text; identifiers render on the task
    board, in pickers and in line-oriented exports, where embedded line
    breaks only produce visually confusable values. Other C0 controls and
    unpaired surrogates are already rejected by ``PostgresText`` itself.
    DEL (0x7F) and the C1 range (U+0080–U+009F) are not ``< " "`` so
    ``PostgresText`` lets them through; in identifiers they serve only
    terminal-escape/confusable-value attacks, so reject the whole Cc class
    here on top of the tab/LF/CR case. Bidirectional overrides/isolates and
    the Unicode line separators pass the Cc test yet visually reorder or
    split identifiers — ``FORBIDDEN_TEXT_CHARS``
    rejects those too.
    """
    if any(
        char in "\t\n\r" or char in FORBIDDEN_TEXT_CHARS or unicodedata.category(char) == "Cc"
        for char in value
    ):
        raise ValueError(
            "cannot contain tabs, line breaks, control, or directional formatting characters"
        )
    return value


def quarantine_step_due(batch: PurchaseBatch, day: int) -> date:
    """The date of protocol day ``day`` for ``batch``: days 1-3 count from its
    purchase date, day 4 and later from its protocol anchor (its purchase date
    when unset; R53)."""
    start = batch.date if day <= 3 else (batch.protocol_anchor_date or batch.date)
    return start + timedelta(days=day - 1)


def quarantine_protocol_day(batch: PurchaseBatch, on: date) -> int:
    """The protocol day ``on`` is for ``batch``, counted from its anchor (day 1
    is the anchor day; the inverse of quarantine_step_due for day 4 on)."""
    anchor = batch.protocol_anchor_date or batch.date
    return (on - anchor).days + 1


def long_hot_journey(batch: PurchaseBatch) -> bool:
    """R66: a journey over 6 hours in April-June ('vet to check at day 4 and
    day 11' on the arrival duty)."""
    hours = batch.transport_hours
    return (
        hours is not None
        and hours > QUARANTINE_LONG_JOURNEY_HOURS
        and batch.date.month in QUARANTINE_HOT_MONTHS
    )


def _step_applies(step: QuarantineStep, batch: PurchaseBatch) -> bool:
    if step.enabled_by == HS_STEP_SWITCH and not batch.hs_in_protocol:
        return False
    if step.only_for == FEMALES_OR_SIRES:
        # An unknown (legacy) sex keeps the visit: never fewer checks.
        return batch.sex != "M" or batch.purpose == PurchasePurpose.BREEDING_SIRE.value
    return True


def quarantine_schedule(batch: PurchaseBatch) -> list[QuarantineTaskSpec]:
    """Due-dated quarantine task definitions for a purchase batch: the
    SCHEDULED steps of QUARANTINE_STEPS it gets (I1: a pure function of its
    date, protocol anchor, sex, purpose and HS flag). HS steps only with
    ``hs_in_protocol`` (Q7); the day-30 vet visit only for a batch of females
    or one bought as breeding sires (R19); a male batch's release carries the
    male key (animals-01).

    Titles reference the batch by its opaque id only. They surface on the
    task board to every role covering the protocol categories, while the
    supplier name is procurement data gated behind ``purchases.view`` — so
    it must not travel inside the title. (Legacy rows may still carry the
    old ``[<supplier> #id]`` prefix; title parsers strip any bracketed
    prefix.)
    """
    schedule: list[QuarantineTaskSpec] = []
    prefix = f"[Batch #{batch.id}] "
    for step in QUARANTINE_STEPS:
        if step.kind != QuarantineStepKind.SCHEDULED or step.day is None:
            continue
        if not _step_applies(step, batch):
            continue
        title_key = step.title_key
        protocol_title = step.title
        if title_key == QUARANTINE_RELEASE_TITLE_KEY and batch.sex == "M":
            # animals-01 / UI decision 7: a male batch is released to
            # MALE_KIDS. The pens actually named are read from the batch's
            # quarantined animals when the duty is read (api._shared), since
            # a sex can be corrected after purchase.
            title_key = QUARANTINE_RELEASE_MALES_TITLE_KEY
            protocol_title = quarantine_release_phrase([Bucket.MALE_KIDS.value])
        due_date = quarantine_step_due(batch, step.day)
        title_args: dict[str, object] = {
            "batch_id": batch.id,
            "day": step.day,
            "due_date": due_date.isoformat(),
        }
        if step.title_key == "quarantine_arrival_inspection" and long_hot_journey(batch):
            # R66: the vet checks the batch on days 4 and 11.
            title_args["long_hot_journey"] = True
            protocol_title = f"{protocol_title}{_LONG_HOT_JOURNEY_RIDER}"
        schedule.append(
            {
                "due_date": due_date,
                "category": step.category.value,
                "title": f"{prefix}{protocol_title}",
                "title_key": title_key,
                "title_args": title_args,
            }
        )
    return schedule


def fitted_tag_list(head: str, tags: Sequence[str], *, limit: int = MAX_TASK_TITLE_LENGTH) -> str:
    """``head`` followed by ': ' and as many leading ``tags`` as fit within
    ``limit`` characters, the rest counted ('+3 more'), never cut mid-tag.
    The title_args keep every tag: only the English title is bounded."""
    if not tags:
        return head[:limit]
    for shown in range(len(tags), -1, -1):
        rest = len(tags) - shown
        parts = [*tags[:shown], *([f"+{rest} more"] if rest else [])]
        title = f"{head}: {', '.join(parts)}"
        if len(title) <= limit:
            return title
    return head[:limit]


def quarantine_step_spec(
    batch: PurchaseBatch,
    key: str,
    due: date,
    *,
    animals: Sequence[tuple[int, str]] = (),
    extra: Mapping[str, object] | None = None,
) -> QuarantineTaskSpec:
    """The spec of one CONDITIONAL or GOAT_LIST step of ``batch`` due on
    ``due`` (services/quarantine_steps builds them): a goat-list step names
    its goats (``animals``: (id, tag) pairs) in title_args ``animal_ids`` and
    ``tags``, every one of them, and in its English title as many as fit
    ('+N more'). ``extra`` joins its title_args. Raises KeyError for a key that
    is no such step."""
    step = QUARANTINE_STEP_BY_KEY[key]
    if step.kind == QuarantineStepKind.SCHEDULED:
        raise KeyError(f"{key!r} is a scheduled step: quarantine_schedule builds it")
    prefix = f"[Batch #{batch.id}] "
    ordered = sorted(set(animals))
    title_args: dict[str, object] = {
        "batch_id": batch.id,
        "day": quarantine_protocol_day(batch, due),
        "due_date": due.isoformat(),
        **(extra or {}),
    }
    head = f"{prefix}{step.title}"
    if step.kind == QuarantineStepKind.GOAT_LIST:
        title_args["animal_ids"] = [animal_id for animal_id, _tag in ordered]
        title_args["tags"] = [tag for _animal_id, tag in ordered]
        title = fitted_tag_list(head, [tag for _animal_id, tag in ordered])
    else:
        title = head[:MAX_TASK_TITLE_LENGTH]
    return {
        "due_date": due,
        "category": step.category.value,
        "title": title,
        "title_key": key,
        "title_args": title_args,
    }
