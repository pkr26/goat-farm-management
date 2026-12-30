"""Computed domain logic (shared by routes, tests, and later phases)."""

from __future__ import annotations

import unicodedata
from collections.abc import Collection, Iterable, Mapping, Sequence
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
    # quarantine-v2 round B (R58): every goat in the quarantine shed, whatever
    # its batch (the skin treatment and its repeat; round C: the cycle's).
    WARD = "WARD"
    FMD_BOOSTER_DUE = "FMD_BOOSTER_DUE"
    ET_BOOSTER_DUE = "ET_BOOSTER_DUE"
    HS_BOOSTER_DUE = "HS_BOOSTER_DUE"


class QuarantineStepClose(StrEnum):
    """How a step is closed: DONE, the duty's Done; HEALTH_RECORD, the linked
    batch VACCINE or DEWORMING record (requires_form); round B: ARRIVAL_FORM,
    the arrival check (POST /api/quarantine/batches/{id}/arrival-inspection);
    SAMPLES_FORM, the samples form (POST /api/health/test-results/samples);
    TREATMENT_RECORD, the duty's Done once a live TREATMENT of the step's drug
    class covers every goat it lists (services/test_results). The check,
    release and clean-out forms come with round C."""

    DONE = "DONE"
    HEALTH_RECORD = "HEALTH_RECORD"
    ARRIVAL_FORM = "ARRIVAL_FORM"
    SAMPLES_FORM = "SAMPLES_FORM"
    TREATMENT_RECORD = "TREATMENT_RECORD"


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
_ARRIVAL = QuarantineStepClose.ARRIVAL_FORM
_SAMPLES = QuarantineStepClose.SAMPLES_FORM
_TREATMENT = QuarantineStepClose.TREATMENT_RECORD
_WARD = QuarantineStepScope.WARD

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
# quarantine-v2 round B, repair 1 (D5): a goat's own re-drench (R18 (2)) and
# her own fluke drench (R16 (2)), as drench catch-up variants
# (title_args.redrench, title_args.fluke). Repair 4: the re-drench variant
# keeps its siblings' levamisole rule (R9, Q14: a doe bought in kid with no
# pregnancy on record has only the duty's words).
QUARANTINE_DRENCH_CATCH_UP_REDRENCH_TITLE = (
    "Re-drench catch-up (the four drugs again by each goat's weight, by mouth; oral "
    "moxidectin for ivermectin if you have it; no levamisole for a doe whose udder is filling)"
)
QUARANTINE_DRENCH_CATCH_UP_FLUKE_TITLE = (
    "Fluke drench catch-up (triclabendazole only, by mouth, by each goat's weight; no vaccine "
    "today)"
)
# R18 (2), the register's swap (an owner decision: docs/clinical-signoff.md).
QUARANTINE_OXYCLOZANIDE_CLAUSE = (
    " — amphistome eggs were found: oxyclozanide 15 mg/kg in place of closantel, not both"
)
# Repair 4: a re-drench with that swap, worded shorter, so that the 200-character
# title keeps the swap and the levamisole rule whole (the app's own text, en
# and te, keeps every word: frontend lib/task-title.ts).
QUARANTINE_REDRENCH_OXYCLOZANIDE_TITLE = (
    "Re-drench after a failed worm count: the four drugs again by each goat's own weight; "
    "amphistome eggs were found: oxyclozanide 15 mg/kg in place of closantel, not both"
)
QUARANTINE_DRENCH_CATCH_UP_REDRENCH_OXYCLOZANIDE_TITLE = (
    "Re-drench catch-up (four drugs again by weight, by mouth; oxyclozanide 15 mg/kg in place of "
    "closantel, not both; no levamisole for a doe whose udder is filling)"
)
# R4 'before any drench' (repair 1, IR20): the presumptive fluke drench. Repair
# 3: also when the pre-drench pool was resulted without its sedimentation's
# Fasciola count (services/quarantine_drench_chains.fluke_counted).
QUARANTINE_BASELINE_MISSED_CLAUSE = (
    " — no fluke egg count from before the first drench, so it is given to be safe"
)
# R43 read strictly (repair 1): a suspected case's second blood test.
QUARANTINE_BRUCELLOSIS_RBPT_CONFIRM_TITLE = (
    "Vet: blood for the second brucellosis test (RBPT, and iELISA or CFT on the same serum)"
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
# quarantine-v2 round B. Skin parasites (R58, R59), tick fever (R61).
QUARANTINE_SKIN_TREATMENT_TITLE = (
    "Ticks, lice or mange found: treat every goat in the quarantine shed by the drug's label "
    "(late-pregnant does: spot treatment only) and record it as a treatment"
)
# Repair 4: both second treatments keep the first one's rule for a doe late in
# pregnancy (pa-02 (3)): she is further on by then.
QUARANTINE_SKIN_REPEAT_TITLE = (
    "Skin parasite treatment again, 14 days after the first, for every goat in the quarantine "
    "shed (late-pregnant does: spot treatment only): record it as a treatment"
)
# Repair 5: a treatment for some of the shed's goats (a load that came later, a
# goat dosed on another day) names them; the others are not due.
QUARANTINE_SKIN_TREATMENT_SOME_TITLE = (
    "Ticks, lice or mange found: treat only these goats today by the drug's label (late-pregnant "
    "does: spot treatment only) and record it as a treatment"
)
QUARANTINE_SKIN_REPEAT_SOME_TITLE = (
    "Skin parasite treatment again, 14 days after their last, only for these goats (late-pregnant "
    "does: spot treatment only): record it as a treatment"
)
QUARANTINE_SKIN_REPEAT_LATE_TITLE = (
    "Skin parasite second treatment for goats that came after the first treatment (late-pregnant "
    "does: spot treatment only)"
)
# Repair 6: a duty for every goat in the shed names those somebody left out of it,
# and those left out of the treatment before it, whom this one asks about again.
QUARANTINE_LEAVE_OUT_CLAUSE = " — leave out"
QUARANTINE_ASK_FIRST_CLAUSE = " — ask first about"
# Repair 7 (R60): the shed's treatment a tick recheck found not to have worked, asked
# again with the farm's next tick drug (services/tick_checks); and, on any other
# skin treatment, which drug the ticks survived here.
TICK_NEXT_DRUG_TEXT: Mapping[str, str] = MappingProxyType(
    {
        "PYRETHROID": "a pyrethroid from the farm's list",
        "AMITRAZ": "amitraz",
        "VET": "the drug the vet names",
    }
)
QUARANTINE_SKIN_RETREAT_PHRASE = "Ticks survived"
QUARANTINE_SKIN_RETREAT_TITLE = (
    f"{QUARANTINE_SKIN_RETREAT_PHRASE} {{failed}} on {{on}}: treat every goat in the quarantine "
    "shed again, {next} by its label (late-pregnant does: spot treatment only)"
)
QUARANTINE_SKIN_RETREAT_SOME_TITLE = (
    f"{QUARANTINE_SKIN_RETREAT_PHRASE} {{failed}} on {{on}}: treat only these goats again, "
    "{next} by its label (late-pregnant does: spot treatment only)"
)
QUARANTINE_TICK_DRUG_CLAUSE = " — ticks survived {failed} here: use {next}"
QUARANTINE_SKIN_SCRAPING_TITLE = (
    "Vet: skin scraping of the itchy, crusted goats (kept apart, gloves on)"
)
QUARANTINE_MANGE_TREATMENT_TITLE = (
    "Mange: clip the hair and remove the crusts, then the vet's ivermectin injection"
)
QUARANTINE_MANGE_REPEAT_TITLE = (
    "Mange treatment again, 14 days after the last: the vet's ivermectin injection"
)
QUARANTINE_BLOOD_SMEAR_TITLE = "Vet: blood smear for tick fever of the pale or feverish goats"
QUARANTINE_TICK_FEVER_TREATMENT_TITLE = (
    "Tick fever: the vet's treatment on prescription, recorded as a treatment"
)
# Repair 5: one short-acting dose alone does not cure anaplasmosis.
QUARANTINE_TICK_FEVER_ANAPLASMA_TITLE = (
    "Tick fever (Anaplasma): the vet's treatment on prescription (oxytetracycline: one "
    "long-acting dose, or one dose daily for 3 to 5 days), recorded as a treatment"
)
# Worm counts, one goat's own dung each (OD-9, R16-R18).
QUARANTINE_REDRENCH_COUNTS_TITLE = (
    "Worm egg count after the re-drench: dung from each goat in her own numbered pot"
)
# Repair 5: the day-18 step, when no goat of the batch is 14 days past her
# drench by then: moved to the first day one is, so it names no day.
QUARANTINE_DUNG_COUNTS_MOVED_TITLE = (
    "Dung counts: a dung sample from each goat drenched 14 or more days ago, in her own numbered "
    "pot, to the lab for a worm egg count"
)
QUARANTINE_COUNT_CATCH_UP_TITLE = (
    "Worm egg count catch-up: dung from each goat in her own numbered pot"
)
QUARANTINE_RESAMPLE_TITLE = "Take the sample again (the last one failed or was not taken)"
QUARANTINE_RESCAN_TITLE = "Vet: pregnancy scan again (the last scan was not sure)"
# Repair 5: she was never scanned that day, or the scan was another goat's.
QUARANTINE_RESCAN_MISSED_TITLE = "Vet: pregnancy scan of a goat not scanned yet"
# A buck kept for breeding after day 1 was never asked the Johne's dung test.
QUARANTINE_FIRST_DUNG_TITLE = "Dung sample for the Johne's test (PCR) of a buck kept for breeding"
# Brucellosis (R39-R43), Johne's (R5, R45).
QUARANTINE_BRUCELLOSIS_RBPT_TITLE = "Vet: blood for the brucellosis test (RBPT)"
QUARANTINE_BRUCELLOSIS_CONFIRM_TITLE = (
    "Vet: brucellosis confirmation test (iELISA or CFT) of the reactors, kept apart"
)
QUARANTINE_BRUCELLOSIS_RECONFIRM_TITLE = (
    "Vet: second brucellosis confirmation test, 30 or more days after the first negative"
)
QUARANTINE_BRUCELLOSIS_RETEST_TITLE = (
    "Vet: brucellosis retest (RBPT) of the goats kept with a reactor, 30+ days after she left"
)
# Repair 5 (R3): the arrival check said the day-1 footbath was not done. The
# protocol's own bath (day 1, day 45) the next morning.
QUARANTINE_FOOTBATH_TITLE = (
    "Footbath this morning (10% zinc sulfate, 5-10 minutes, then at least 1 hour on a dry "
    "floor): it was not done at the arrival check"
)
QUARANTINE_JOHNES_RETEST_TITLE = (
    "Vet: Johne's retest: each goat's own dung PCR (and a fresh blood ELISA when asked)"
)

QUARANTINE_STEPS: tuple[QuarantineStep, ...] = (
    QuarantineStep(
        1,
        TaskCategory.QUARANTINE,
        "quarantine_arrival_inspection",
        "Day 1: after rest in shade with water: temperature, weight, FAMACHA, body score and "
        "teeth of every goat; skin, mouth, lumps, feet; footbath",
        _SCHEDULED,
        _BATCH,
        close=_ARRIVAL,
    ),
    QuarantineStep(
        1,
        TaskCategory.QUARANTINE,
        "quarantine_dung_sample",
        "Day 1: before any drench, one pooled dung sample from 10 goats (every goat if fewer; "
        "note the tags) for worm, fluke and coccidia eggs; quarantine dung goes to its own heap",
        _SCHEDULED,
        _BATCH,
        close=_SAMPLES,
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
        close=_SAMPLES,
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
        close=_SAMPLES,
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
    # quarantine-v2 round B: created by the arrival check and by results
    # (services/test_results). Skin parasites, treated only when found (R58):
    # every goat in the shed, recorded as treatments, repeated 14 days later.
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_skin_treatment",
        QUARANTINE_SKIN_TREATMENT_TITLE,
        _CONDITIONAL,
        _WARD,
        close=_TREATMENT,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_skin_repeat",
        QUARANTINE_SKIN_REPEAT_TITLE,
        _CONDITIONAL,
        _WARD,
        close=_TREATMENT,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_skin_repeat_late",
        QUARANTINE_SKIN_REPEAT_LATE_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_TREATMENT,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_skin_scraping",
        QUARANTINE_SKIN_SCRAPING_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_SAMPLES,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_mange_treatment",
        QUARANTINE_MANGE_TREATMENT_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_TREATMENT,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_mange_repeat",
        QUARANTINE_MANGE_REPEAT_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_TREATMENT,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_blood_smear",
        QUARANTINE_BLOOD_SMEAR_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_SAMPLES,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_tick_fever_treatment",
        QUARANTINE_TICK_FEVER_TREATMENT_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_TREATMENT,
    ),
    # Repair 5 (R3): a footbath missed on day 1.
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_footbath",
        QUARANTINE_FOOTBATH_TITLE,
        _CONDITIONAL,
        _BATCH,
    ),
    # Worm counts per goat (OD-9): after a re-drench, a missed sample, a
    # spoiled one.
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_redrench_counts",
        QUARANTINE_REDRENCH_COUNTS_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_SAMPLES,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_count_catch_up",
        QUARANTINE_COUNT_CATCH_UP_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_SAMPLES,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_resample",
        QUARANTINE_RESAMPLE_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_SAMPLES,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_rescan",
        QUARANTINE_RESCAN_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_SAMPLES,
    ),
    # Brucellosis (R39-R43) and Johne's (R5, R45) chains.
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_brucellosis_rbpt",
        QUARANTINE_BRUCELLOSIS_RBPT_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_SAMPLES,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_brucellosis_confirm",
        QUARANTINE_BRUCELLOSIS_CONFIRM_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_SAMPLES,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_brucellosis_reconfirm",
        QUARANTINE_BRUCELLOSIS_RECONFIRM_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_SAMPLES,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_brucellosis_retest",
        QUARANTINE_BRUCELLOSIS_RETEST_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_SAMPLES,
    ),
    QuarantineStep(
        None,
        TaskCategory.QUARANTINE,
        "quarantine_johnes_retest",
        QUARANTINE_JOHNES_RETEST_TITLE,
        _GOAT_LIST,
        _GOATS,
        close=_SAMPLES,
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
# Repair 1 (D5): the goat-list steps' variant phrases (quarantine_step_title),
# fixed phrases too (services/health protocol_phrase_of); repair 6: and the
# shed's two treatments, which name the goats left out of them.
QUARANTINE_GOAT_LIST_VARIANT_PHRASES: tuple[str, ...] = (
    QUARANTINE_DRENCH_CATCH_UP_REDRENCH_TITLE,
    QUARANTINE_DRENCH_CATCH_UP_REDRENCH_OXYCLOZANIDE_TITLE,
    QUARANTINE_DRENCH_CATCH_UP_FLUKE_TITLE,
    QUARANTINE_BRUCELLOSIS_RBPT_CONFIRM_TITLE,
    QUARANTINE_SKIN_TREATMENT_TITLE,
    QUARANTINE_SKIN_REPEAT_TITLE,
    QUARANTINE_SKIN_TREATMENT_SOME_TITLE,
    QUARANTINE_SKIN_REPEAT_SOME_TITLE,
    QUARANTINE_RESCAN_MISSED_TITLE,
    QUARANTINE_FIRST_DUNG_TITLE,
    QUARANTINE_TICK_FEVER_ANAPLASMA_TITLE,
    QUARANTINE_SKIN_RETREAT_PHRASE,
)


def tick_drug_words(args: Mapping[str, object]) -> dict[str, str]:
    """The drug the ticks survived and the farm's next one, in English."""
    failed = args.get("failed")
    names = [str(code).replace("_", " ") for code in failed] if isinstance(failed, list) else []
    return {
        "failed": ", ".join(names),
        "next": TICK_NEXT_DRUG_TEXT.get(str(args.get("next")), "the farm's next tick drug"),
    }


def quarantine_step_title(step: QuarantineStep, args: Mapping[str, object]) -> str:
    """A step's English phrase for its args (repair 1, D5): a drench catch-up's
    re-drench or fluke variant, the second brucellosis test, and the
    oxyclozanide and missed-baseline clauses (repair 4: a re-drench with the
    oxyclozanide swap has its own shorter phrase, within the title's length)."""
    key = step.title_key
    title = step.title
    oxyclozanide = bool(args.get("oxyclozanide"))
    if key == "quarantine_drench_catch_up":
        if args.get("fluke"):
            title = QUARANTINE_DRENCH_CATCH_UP_FLUKE_TITLE
        elif args.get("redrench"):
            title = (
                QUARANTINE_DRENCH_CATCH_UP_REDRENCH_OXYCLOZANIDE_TITLE
                if oxyclozanide
                else QUARANTINE_DRENCH_CATCH_UP_REDRENCH_TITLE
            )
        elif oxyclozanide:
            title += QUARANTINE_OXYCLOZANIDE_CLAUSE
    elif key == "quarantine_redrench" and oxyclozanide:
        title = QUARANTINE_REDRENCH_OXYCLOZANIDE_TITLE
    elif key == "quarantine_brucellosis_rbpt" and args.get("confirm"):
        title = QUARANTINE_BRUCELLOSIS_RBPT_CONFIRM_TITLE
    elif key in ("quarantine_skin_treatment", "quarantine_skin_repeat") and args.get("retreat"):
        again = (
            QUARANTINE_SKIN_RETREAT_SOME_TITLE
            if args.get("some_goats")
            else QUARANTINE_SKIN_RETREAT_TITLE
        )
        title = again.format(on=args.get("failed_on"), **tick_drug_words(args))
    elif key == "quarantine_skin_treatment" and args.get("some_goats"):
        title = QUARANTINE_SKIN_TREATMENT_SOME_TITLE
    elif key == "quarantine_skin_repeat" and args.get("some_goats"):
        title = QUARANTINE_SKIN_REPEAT_SOME_TITLE
    elif key == "quarantine_rescan" and args.get("missed"):
        title = QUARANTINE_RESCAN_MISSED_TITLE
    elif key == "quarantine_resample" and args.get("first_sample"):
        title = QUARANTINE_FIRST_DUNG_TITLE
    elif key == "quarantine_tick_fever_treatment" and args.get("organism") == "ANAPLASMA":
        title = QUARANTINE_TICK_FEVER_ANAPLASMA_TITLE
    if key == "quarantine_fluke_drench" and args.get("baseline_missed"):
        title += QUARANTINE_BASELINE_MISSED_CLAUSE
    return title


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


def _rows(value: object) -> list[Mapping[str, object]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def left_out_for_good(args: Mapping[str, object]) -> frozenset[int]:
    """The goats a person left out of a treatment duty with no day to ask them
    again (title_args ``left_out``)."""
    return frozenset(
        goat
        for item in _rows(args.get("left_out"))
        if isinstance(goat := item.get("animal_id"), int) and not item.get("again_on")
    )


def left_out_words(rows: object, goats: Collection[int]) -> str:
    """Why these goats were left out, in the words of whoever left them out: 'B1-03,
    B1-07: Too young for the label; B1-04: Near kidding'. A duty closed because
    of it says so in no language of the system's."""
    said: dict[str, list[str]] = {}
    for item in _rows(rows):
        if item.get("animal_id") in goats:
            said.setdefault(str(item.get("reason") or ""), []).append(str(item.get("tag") or ""))
    return "; ".join(f"{', '.join(tags)}: {reason}" for reason, tags in said.items())


def treated_already(args: Mapping[str, object]) -> frozenset[int]:
    """The goats of an open treatment duty whose treatment is recorded (title_args
    ``treated_ids``, services/quarantine_settle): nobody treats them again."""
    raw = args.get("treated_ids")
    return frozenset(
        item for item in (raw if isinstance(raw, list) else ()) if isinstance(item, int)
    )


def _with_clause(title: str, clause: str, tags: Sequence[str]) -> str:
    """The title with the clause and as many of its tags as fit, or as it is."""
    named = fitted_tag_list(f"{title}{clause}", tags)
    return named if tags and named.startswith(f"{title}{clause}: ") else title


def quarantine_step_spec(
    batch: PurchaseBatch,
    key: str,
    due: date,
    *,
    animals: Sequence[tuple[int, str]] = (),
    extra: Mapping[str, object] | None = None,
) -> QuarantineTaskSpec:
    """The spec of one CONDITIONAL or GOAT_LIST step of ``batch`` due on
    ``due`` (services/quarantine_steps builds them): a goat-list step, and a
    shed-wide one, names its goats (``animals``: (id, tag) pairs) in title_args
    ``animal_ids`` and ``tags``, every one of them, and in its English title as
    many as fit ('+N more'), less those left out of it for good and those already
    treated; a shed-wide step for every goat in the shed names only those left out
    (' — leave out: B1-03') and any left out of the treatment before it (' — ask
    first about: B1-04'). A skin treatment says which drug the ticks survived here.
    ``extra`` joins its title_args. Raises KeyError for a key that is no such
    step."""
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
    head = f"{prefix}{quarantine_step_title(step, title_args)}"
    shed_wide = step.scope == QuarantineStepScope.WARD and bool(ordered)
    if step.kind == QuarantineStepKind.GOAT_LIST or shed_wide:
        title_args["animal_ids"] = [animal_id for animal_id, _tag in ordered]
        title_args["tags"] = [tag for _animal_id, tag in ordered]
    left, treated = left_out_for_good(title_args), treated_already(title_args)
    out = [tag for animal_id, tag in ordered if animal_id in left]
    kept = [tag for animal_id, tag in ordered if animal_id not in left]
    asked = [
        tag for animal_id, tag in ordered if animal_id not in left and animal_id not in treated
    ]
    if step.kind == QuarantineStepKind.GOAT_LIST or title_args.get("some_goats"):
        title = fitted_tag_list(head, asked or kept or out)
        out = out if not kept else []
    else:
        title = head[:MAX_TASK_TITLE_LENGTH]
    before = {
        item["animal_id"]
        for item in _rows(title_args.get("left_out_before"))
        if isinstance(item.get("animal_id"), int)
    }
    again = [tag for animal_id, tag in ordered if animal_id in before]
    title = _with_clause(title, QUARANTINE_LEAVE_OUT_CLAUSE, out)
    title = _with_clause(title, QUARANTINE_ASK_FIRST_CLAUSE, again)
    if title_args.get("next") and not title_args.get("retreat"):
        drug = QUARANTINE_TICK_DRUG_CLAUSE.format(**tick_drug_words(title_args))
        title = f"{title}{drug}" if len(title) + len(drug) <= MAX_TASK_TITLE_LENGTH else title
    return {
        "due_date": due,
        "category": step.category.value,
        "title": title,
        "title_key": key,
        "title_args": title_args,
    }
