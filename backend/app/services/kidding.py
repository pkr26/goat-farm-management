"""Kidding."""

import secrets
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TypedDict

from sqlalchemy import and_, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    HISTORY_OVERRIDE_REASON_PREFIX,
    MAX_ANIMAL_TAG_LENGTH,
    MAX_TASK_TITLE_LENGTH,
    Animal,
    AnimalSource,
    AnimalStatus,
    BirthType,
    BreedingOutcome,
    BreedingRecord,
    Bucket,
    BucketMove,
    DamVaccineStatus,
    Farm,
    HealthEventType,
    KiddingRecord,
    KidEntry,
    KidStatus,
    Task,
    TaskCategory,
    TaskStatus,
    VaccineTemplate,
)
from ..models.species import GOAT_PROFILE
from ..utils import add_months, today, utcnow
from ._common import (
    _add_task,
    _clear_task_rejection,
    _kidding_record_of,
    _load_doe,
    _pending_tasks_for,
)
from .animals import (
    TAG_RESERVED_DETAIL,
    _tag_exists,
    awaits_batch_release,
    born_in_quarantine_clause,
    is_reserved_batch_tag,
    move_animal,
    pending_batch_release_date,
)
from .health import (
    ET_TEMPLATE,
    ET_TEMPLATES,
    KID_EARLY_ET_BOOSTER_KEY,
    KID_EARLY_ET_BOOSTER_TITLE,
    KID_EARLY_ET_KEY,
    KID_EARLY_ET_NEXT_DUE_AUTHORITY,
    KID_EARLY_ET_TITLE,
    POST_KIDDING_ET_TT_KEY,
    POST_KIDDING_ET_TT_TITLE,
    POST_KIDDING_TT_KEY,
    POST_KIDDING_TT_TITLE,
    TETANUS_TEMPLATE,
    DoseRecord,
    NextDueOverride,
    ProgrammeEvidence,
    load_dose_evidence,
    programmes_given_by_task,
    record_programme_names,
)
from .vaccine_course import (
    BOOSTER_COUNT_MIN_DAYS,
    course_complete_at_kidding,
    dam_boosted,
    dated_booster_in_course_range,
    in_pre_kidding_window,
    next_vaccination_session,
    starts_early_course,
    valid_dose_from,
)
from .young_stock import POSTPARTUM_VACCINE_DELAY_DAYS

# Per-litter early-life parasite checks (health-03). Plain HEALTH_CHECK
# duties linked to the pregnancy, not to the dam: the dam's death or sale
# early-weans her kids and cancels her own duties, but an orphaned litter
# still needs both checks. skip_litter_checks_without_survivors closes them
# once no kid of the litter is left in the herd.
KID_COCCIDIOSIS_CHECK_KEY = "kid_coccidiosis_check"
KID_WEANING_PARASITE_CHECK_KEY = "kid_weaning_parasite_check"
KID_LITTER_CHECK_KEYS = (KID_COCCIDIOSIS_CHECK_KEY, KID_WEANING_PARASITE_CHECK_KEY)
# Coccidiosis peaks at 5-8 weeks of age (oocyst pressure builds in the
# kidding pen from about 3 weeks): the template catalogue's anti-coccidial
# drench is due at 1 month. The check precedes the peak.
KID_COCCIDIOSIS_CHECK_DAY = 28
# LITTER-CHECKS (register, 18 December 2026; kidding-litter-and-colostrum):
# the fixed rules the two checks state. Watery or bloody scours in a kid from
# KID_SCOURS_COCCIDIOSTAT_MIN_AGE_DAYS (3 weeks) to
# KID_SCOURS_COCCIDIOSTAT_MAX_AGE_MONTHS (6 months) old: a coccidiostat the
# same day (toltrazuril 20 mg/kg once up to 6 weeks and 20 kg, otherwise
# amprolium 50 mg/kg daily for 5 days) plus fluids and a same-day sample.
# KID_OPG_RECHECK oocysts per gram or more without scours: new bedding and a
# recount KID_OPG_RECOUNT_DAYS later, no drug. At weaning,
# KID_WEANING_EPG_TREAT_ALL worm eggs per gram or more in the litter's pooled
# sample: drench every kid of the litter; below it only kids at FAMACHA 3 or
# more.
KID_SCOURS_COCCIDIOSTAT_MIN_AGE_DAYS = 21
KID_SCOURS_COCCIDIOSTAT_MAX_AGE_MONTHS = 6
KID_OPG_RECHECK = 5000
KID_OPG_RECOUNT_DAYS = 7
KID_WEANING_EPG_TREAT_ALL = 400
# LITTER-CHECKS: "toltrazuril 20 mg/kg once for kids up to 6 weeks and 20 kg;
# otherwise amprolium" (the Toltranil label limits indoor lambs to 6 weeks and
# 20 kg: its metabolite persists in soil). A litter older than
# TOLTRAZURIL_MAX_AGE_DAYS on the day its day-28 check is judged gets no
# problem-window toltrazuril; the flagged title names the weight limit and
# amprolium for a scouring kid given no toltrazuril.
TOLTRAZURIL_MAX_AGE_DAYS = 42
TOLTRAZURIL_MAX_WEIGHT_KG = 20
# LITTER-CHECKS problem window: once coccidiosis is confirmed in a litter
# (KiddingRecord.coccidiosis_confirmed_on: scours with oocysts, or a
# post-mortem), the window's other litters still to have their day-28 check,
# this year and the same window next year, get toltrazuril 20 mg/kg once at
# that check, for each kid up to 6 weeks and 20 kg not yet given a
# coccidiosis drug, without waiting for a sample (the register's "remaining
# litters"). The confirmed litter's own check keeps the sample rule: on
# confirmation every kid of 3 weeks to 6 months in its pen is treated by the
# scours rule, unless its kids were under KID_SCOURS_COCCIDIOSTAT_MIN_AGE_DAYS
# old on the confirmation date (below the pen treatment's floor), when its
# check gets the toltrazuril too (in_coccidiosis_problem_window). The app
# keeps no kidding-window calendar: a litter kidded no more than this many
# days from the confirmed litter's kidding date, or from that date a year
# later, is in its window. 46 days is the longest of the farm's three kidding
# windows (15 June-31 July, 15 October-30 November; A, 15 February-31 March,
# is 45 in a leap year), which are about 2.5 months apart, so no window
# reaches the next.
COCCIDIOSIS_PROBLEM_WINDOW_DAYS = 46
# Serialises a farm's coccidiosis confirmations against its kiddings
# (pg_advisory_xact_lock(namespace, farm id)): a kidding judges its day-28
# check's window, and a confirmation re-judges the pending checks, one at a
# time, so a litter recorded while a case is being confirmed is never missed.
COCCIDIOSIS_WINDOW_LOCK_NAMESPACE = 4721
# kidding-litter-and-colostrum (register Q6): a kid without colostral ET
# protection (KidEntry.colostral_et_protected False) gets ET this many days
# after its birth, from its own duty, with a booster dated
# KID_EARLY_ET_BOOSTER_DAYS after the dose. The record route stores that
# booster on the kid's first ET dose below ET's valid window, or a copy of it
# under 14 days later, however it is recorded (the duty, the kid's own page, a
# pen record: kid_early_et_first_doses), unless a single-animal record gives
# its own date or the record's date is 14 to 42 days after the dose. The dated
# booster comes from the monthly ET booster round, or, while the kid is still
# in its dam's purchase quarantine on that date, from a second duty of its own
# (schedule_kid_early_et_booster). These kids skip the 2-month ET round: the
# early dose and its dated booster are an early course
# (services/vaccine_course.early_course_dose_counts).
KID_ET_UNPROTECTED_DAM_DAY = 7
KID_EARLY_ET_BOOSTER_DAYS = 28
# Register Q14 and the pregnancy programme's lactation row: a dam left with no
# live kid gets a daily udder check for this many days (drying off: heat,
# hardness, swelling or clots mean mastitis).
DRY_OFF_UDDER_CHECK_DAYS = 14
DRY_OFF_UDDER_CHECK_KEY = "dry_off_udder_check"
# The vaccine duties a kidding puts on the board for her kids and for her
# (health.KID_EARLY_ET_KEY ...): their record closes them, and a dose of their
# vaccine recorded any other way closes them too (close_answered_kidding_doses).
KIDDING_VACCINE_DUTY_KEYS: frozenset[str] = frozenset(
    {KID_EARLY_ET_KEY, KID_EARLY_ET_BOOSTER_KEY, POST_KIDDING_ET_TT_KEY, POST_KIDDING_TT_KEY}
)


# Where a kid lives with its dam until weaning: RECOVERY, or QUARANTINE for a
# litter born to a doe still in her purchase quarantine (breeding-01).
DEPENDENT_KID_BUCKETS = (Bucket.RECOVERY.value, Bucket.QUARANTINE.value)


def left_dams_care_clause(
    animal_id: ColumnElement[int] | InstrumentedAttribute[int] | int,
) -> ColumnElement[bool]:
    """A recorded move that took ``animal_id`` out of its dam's care.

    Out of RECOVERY (weaning, an orphan's early wean), or out of QUARANTINE to
    anywhere but RECOVERY: the batch release moves a dam's quarantine-born
    kids to RECOVERY with her (breeding-01), which is no weaning, while an
    orphan's release to the kid pens is. History overrides are corrections,
    never proof of weaning.
    """
    return and_(
        BucketMove.animal_id == animal_id,
        or_(
            BucketMove.from_bucket == Bucket.RECOVERY.value,
            and_(
                BucketMove.from_bucket == Bucket.QUARANTINE.value,
                BucketMove.to_bucket != Bucket.RECOVERY.value,
            ),
        ),
        func.coalesce(BucketMove.reason, "").not_like(f"{HISTORY_OVERRIDE_REASON_PREFIX}%"),
    )


def weaned_from_recovery_clause(
    animal: type[Animal] = Animal,
    *,
    on_or_before: date | None = None,
) -> ColumnElement[bool]:
    """``animal`` has a genuine recorded move out of RECOVERY, dated on or
    before ``on_or_before`` when given: the weaning's proof that it no longer
    depends on its dam.

    The one rule a weaning applies to the dam's other offspring, both when it
    decides whether she rests (services.tasks.complete_task) and when a
    tablet-dated weaning is dated (duties-02, services.tasks
    _dependants_left_after), so the two can never disagree. A farm-born adult
    keeps her dam_id and returns to RECOVERY for her own kidding; her earlier
    genuine exit shows she is no dependant of her dam. History overrides are
    corrections, never proof of weaning. Unlike left_dams_care_clause, a move
    out of QUARANTINE does not count: a weaning moves kids out of RECOVERY
    only, and reads no other pen.
    """
    move = aliased(BucketMove)
    genuine = select(move.id).where(
        move.animal_id == animal.id,
        move.from_bucket == Bucket.RECOVERY.value,
        func.coalesce(move.reason, "").not_like(f"{HISTORY_OVERRIDE_REASON_PREFIX}%"),
    )
    if on_or_before is not None:
        genuine = genuine.where(move.effective_date <= on_or_before)
    return genuine.correlate(animal).exists()


def _in_dams_care_clause() -> ColumnElement[bool]:
    """``Animal`` is a kid still in its dam's care, waiting for its weaning.

    In RECOVERY with no recorded move out of her care (left_dams_care_clause),
    or born in her purchase quarantine and never out of it since
    (born_in_quarantine_clause, breeding-01). A kid an owner put into the
    quarantine pen by a history override is neither: as before breeding-01,
    only RECOVERY holds the litter of a dam outside her batch quarantine.
    """
    left_care = select(BucketMove.id).where(left_dams_care_clause(Animal.id)).correlate(Animal)
    return or_(
        and_(Animal.current_bucket == Bucket.RECOVERY.value, ~left_care.exists()),
        born_in_quarantine_clause(),
    )


@dataclass(frozen=True)
class DamVaccineFacts:
    """A dam's ET and tetanus facts at her kidding (kidding-litter-and-colostrum).

    ``et_status`` / ``tt_status``: DamVaccineStatus (vaccine_course
    dam_boosted over her ET-containing, or tetanus-containing, doses up to the
    kidding). ``et_primed``: her ET course is complete at the kidding
    (vaccine_course.course_complete_at_kidding). ``tt_in_window``: a
    tetanus-containing dose fell in her pre-kidding window.
    """

    et_status: str
    tt_status: str
    et_primed: bool
    tt_in_window: bool

    @property
    def et_boosted(self) -> bool:
        return self.et_status == DamVaccineStatus.BOOSTED.value


async def dam_vaccine_facts(
    db: AsyncSession,
    farm_id: int,
    doe_id: int,
    kidding_date: date,
    expected_kidding_date: date | None,
) -> DamVaccineFacts:
    """The dam's DamVaccineFacts at a kidding on ``kidding_date``.

    Her doses are her live records up to the kidding as every dose reader
    reads them (health.load_dose_evidence and record_programme_names): ET
    and the pre-kidding ET + TT are ET-containing (an "ET + TT" vial recorded
    under Tetanus too); Tetanus, the pre-kidding ET + TT and an ET record
    naming tetanus (a quarantine ET + TT dose) are tetanus-containing.
    """
    templates = list(
        (
            await db.execute(
                select(VaccineTemplate).where(
                    VaccineTemplate.name.in_(sorted(ET_TEMPLATES | {TETANUS_TEMPLATE}))
                )
            )
        ).scalars()
    )
    evidence = (await load_dose_evidence(db, farm_id, [doe_id], templates, upto=kidding_date)).get(
        doe_id, {}
    )

    def dose_dates(names: Collection[str]) -> list[date]:
        found: set[date] = set()
        for template in templates:
            if template.name not in names:
                continue
            programme = evidence.get(template.id)
            if programme is None:
                continue
            primary = (programme.primary,) if programme.primary is not None else ()
            found.update(dose.event_date for dose in (*programme.doses, *primary))
        return sorted(found)

    et_dates = dose_dates(ET_TEMPLATES)
    tt_dates = dose_dates({TETANUS_TEMPLATE})

    def status(dates: Sequence[date]) -> str:
        boosted = dam_boosted(
            dates, kidding_date=kidding_date, expected_kidding_date=expected_kidding_date
        )
        chosen = DamVaccineStatus.BOOSTED if boosted else DamVaccineStatus.NOT_BOOSTED
        return str(chosen.value)

    return DamVaccineFacts(
        et_status=status(et_dates),
        tt_status=status(tt_dates),
        et_primed=course_complete_at_kidding(
            et_dates, kidding_date=kidding_date, expected_kidding_date=expected_kidding_date
        ),
        tt_in_window=any(
            in_pre_kidding_window(
                dose, kidding_date=kidding_date, expected_kidding_date=expected_kidding_date
            )
            for dose in tt_dates
        ),
    )


def colostral_et_protected(
    facts: DamVaccineFacts, *, colostrum_within_2h: bool | None, dam_rejected: bool
) -> bool:
    """A live-born kid's colostral ET protection (register Q6, the kid
    programme's birth row): its dam was BOOSTED, it had colostrum within 2 h
    (recorded yes, never "not recorded") and she did not reject it."""
    return facts.et_boosted and colostrum_within_2h is True and not dam_rejected


def _fit_tag_title(prefix: str, tag: str, suffix: str) -> str:
    """``prefix + tag + suffix`` within the task title column: the tag is the
    fitted part, as services.breeding._fit_generated_title fits it."""
    budget = MAX_TASK_TITLE_LENGTH - len(prefix) - len(suffix)
    return f"{prefix}{tag[: max(budget, 0)]}{suffix}"


class InputShapeError(ValueError):
    """A request whose own dates or counts cannot describe a real kidding.

    Input-shape validation, not a raced lifecycle state: routers map it to
    422 while every other ValueError from ``record_kidding`` stays a 409.
    """


class LitterSizeError(InputShapeError):
    """A litter above the species' biological cap (goat ≤4).

    Input-shape validation, not a raced lifecycle state: routers map it to
    422 while every other ValueError from ``record_kidding`` stays a 409.
    """


class KidSpec(TypedDict):
    """One kid in a kidding record."""

    tag: str  # the router fills the auto "<doe>-K<n>" tag when left blank
    tag_is_explicit: bool
    sex: str
    birth_weight: float | None
    status: str
    mortality_reported_at: date | None
    colostrum_within_2h: bool | None  # None = not recorded
    navel_dipped: bool | None  # None = not recorded
    dam_rejected: bool


async def record_kidding(
    db: AsyncSession,
    farm: Farm,
    br: BreedingRecord,
    kidding_date: date,
    ease: str,
    notes: str,
    kids: list[KidSpec],
    placenta_passed: bool | None = None,
    mastitis_suspected: bool = False,
    created_by_id: int | None = None,
) -> KiddingRecord:
    """Record a kidding. Alive kids auto-create Animal rows (source=BORN,
    dam/sire linked, bucket=RECOVERY). Doe → RECOVERY; WEANING task at +60d,
    postpartum dam check + stall cleanout at +1d (GOAT_PROFILE
    .postpartum_care_lead_days), plus a kid-support duty for a litter that
    missed colostrum or was rejected by the dam. A live litter also gets its
    4-week coccidiosis check and its weaning-day parasite check (health-03),
    stating the register's rules (LITTER-CHECKS; in a coccidiosis problem
    window, another litter's confirmed case, toltrazuril 20 mg/kg once for
    each kid up to 6 weeks and 20 kg not yet treated, unless the litter is
    already past 6 weeks old on the day it is recorded).

    kidding-litter-and-colostrum: the record stores the dam's ET and tetanus
    status (dam_vaccine_facts) and each kid its colostral ET protection; a
    live kid without it gets ET at 7 days old (add_kid_early_et_duty); the
    dam owes a dose after kidding when her ET course is not complete, or her
    pre-kidding dose gave ET only (_add_owed_doses_after_kidding); a dam with
    no live kid gets 14 daily udder checks (add_dry_off_udder_checks).

    quarantine-v2 round B (repairs 3 and 4; R34 (4), R45 (4)): a live kid of a
    dam kept for slaughter only, or born in the quarantine ward beside a
    confirmed Johne's positive, carries the MEAT_ONLY_LITTER bar from birth,
    the kidding entered on the day or late (services/bars.settle_litter_bars).

    Only a confirmed, not-yet-delivered pregnancy of an ACTIVE doe can deliver:
    a sold/dead doe must not "deliver" new stock onto the farm. The kidding
    date must imply a plausible gestation (goats ~150 days) — the accepted
    window covers any real record while rejecting absurd dates that would
    silently corrupt gestation
    statistics. The caller must hold the breeding row's FOR UPDATE lock (and
    the doe's, in that order — animal → breeding → task), so the
    outcome/kidding guards above run against the latest committed state."""
    if br.outcome != BreedingOutcome.CONFIRMED_PREGNANT.value:
        raise ValueError("Kidding requires a confirmed pregnancy")
    if await _kidding_record_of(db, br) is not None:
        raise ValueError("This pregnancy already has a kidding record")
    doe = await _load_doe(db, br)
    if doe.status != AnimalStatus.ACTIVE.value:
        raise ValueError(f"{doe.tag_number} is {doe.status.lower()} — cannot record a kidding")
    profile = GOAT_PROFILE
    gestation = (kidding_date - br.breeding_date).days
    if br.service_date_estimated:
        # breeding-01: the service date is an estimate (the seller's "months
        # pregnant", an expected date, a scan's foetal age), often weeks off.
        # The kidding is anchored on what the farm did observe, the
        # confirmation: on or after it and within the longest goat gestation
        # of it. The 100-day floor would refuse a real kidding whenever the
        # estimate was too late.
        confirmed_on = br.ultrasound_result_date or br.breeding_date
        latest = confirmed_on + timedelta(days=profile.max_gestation_days)
        if not confirmed_on <= kidding_date <= latest:
            raise InputShapeError(
                f"A kidding for this pregnancy (confirmed {confirmed_on.isoformat()}, "
                "service date estimated) must be dated from its confirmation to "
                f"{profile.max_gestation_days} days after it ({latest.isoformat()})"
            )
    elif not profile.min_gestation_days <= gestation <= profile.max_gestation_days:
        # As deterministic an input-shape error as an over-cap litter: the request's own date is
        # absurd, no raced state is involved.
        raise InputShapeError(
            f"Delivery date implies a {gestation}-day gestation — goat "
            f"gestation is ~{profile.gestation_days} days (accepted window "
            f"{profile.min_gestation_days}–{profile.max_gestation_days} days)"
        )
    # breeding-01: a doe bought in kid can deliver during her 45-day
    # quarantine. She and her kids stay there (the kids are born into it) and
    # her purchase batch's release moves them on together. A doe in the
    # quarantine pen with no release pending (a home-bred doe, or one released
    # long ago, isolated there by an owner's override) has nothing to move
    # her kids out, so, as before breeding-01, she is moved out first.
    in_quarantine = doe.current_bucket == Bucket.QUARANTINE.value
    if in_quarantine and not await awaits_batch_release(db, doe):
        raise ValueError(
            f"{doe.tag_number} is in quarantine with no purchase-batch release pending — "
            "move her out of quarantine before recording the kidding"
        )
    # A doe cannot deliver before the scan that confirmed she was carrying.
    # The loss path enforces the same ordering (mark_aborted plus the
    # ck_breeding_loss_after_ultrasound CHECK); a late-entered result date
    # would otherwise leave a delivery predating its own confirmation.
    if br.ultrasound_result_date is not None and kidding_date < br.ultrasound_result_date:
        raise ValueError("Kidding date cannot predate the pregnancy confirmation")
    if len(kids) > profile.max_litter_size:
        raise LitterSizeError(
            f"A kidding cannot deliver more than "
            f"{profile.max_litter_size} kids (recorded {len(kids)})"
        )
    for kid in kids:
        mortality_date = kid["mortality_reported_at"]
        if kid["status"] == KidStatus.DIED.value:
            if mortality_date is None:
                raise ValueError("A died kid requires a mortality date")
            if mortality_date < kidding_date:
                raise ValueError("Kid mortality date cannot predate the kidding date")
            if mortality_date > today(farm.timezone):
                raise ValueError("Kid mortality date cannot be in the future")
        elif mortality_date is not None:
            raise ValueError("Only a died kid may have a mortality date")

    # The tag-namespace triggers (migration d3b5f7c9e024) key their advisory
    # locks on farm_id alone: an `animals` INSERT takes SHARE, while a tagged
    # STILLBORN `kid_entries` INSERT takes EXCLUSIVE. The kid loop below walks
    # the payload in order, so a litter listing a live kid before a stillborn
    # one asks for SHARE and then EXCLUSIVE on the same key inside a single
    # transaction. Two such kiddings in one farm each hold SHARE and each wait
    # for the other to drop it — a lock-upgrade deadlock that rolls the entire
    # kidding back and surfaces as a 500. Acquire the exclusive lock once, up
    # front: it is the very lock the stillborn insert would take anyway, so
    # this adds no new contention class, it only removes the upgrade.
    if any(kid["status"] == KidStatus.STILLBORN.value for kid in kids):
        await db.execute(select(func.pg_advisory_xact_lock(literal(farm.id))))

    # Parity is server-derived (clients never send it): her existing kidding
    # count + 1. Counted before `record` joins the session — sessions run
    # autoflush=False, so a pending row would be invisible to this SELECT and
    # double-counted on any later re-derivation; the pregnancy guard above
    # ensures this transaction has not flushed any KiddingRecord for her yet.
    prior_kiddings: int = (
        await db.execute(
            select(func.count())
            .select_from(KiddingRecord)
            .where(
                KiddingRecord.farm_id == farm.id,
                KiddingRecord.doe_id == doe.id,
            )
        )
    ).scalar_one()
    # kidding-litter-and-colostrum: the dam's ET and tetanus status from her
    # doses up to this kidding (register Q4 and H06-PARTIAL), stored on the
    # record; each kid's colostral ET protection follows from it.
    facts = await dam_vaccine_facts(db, farm.id, doe.id, kidding_date, br.expected_kidding_date)
    record = KiddingRecord(
        farm_id=farm.id,
        doe_id=doe.id,
        date=kidding_date,
        breeding_record_id=br.id,
        ease=ease,
        parity=prior_kiddings + 1,
        placenta_passed=placenta_passed,
        mastitis_suspected=mastitis_suspected,
        notes=notes or None,
        created_by_id=created_by_id,
        dam_et_status=facts.et_status,
        dam_tt_status=facts.tt_status,
    )
    db.add(record)
    await db.flush()

    alive_count = sum(1 for k in kids if k["status"] == KidStatus.ALIVE.value)
    # The litter cap above bounds delivered_count to the species maximum
    # (4 for goats), so the 1-4 map is total; the old >= 5 MULTIPLET branch
    # was unreachable dead code.
    birth_type: BirthType | None = {
        1: BirthType.SINGLE,
        2: BirthType.TWIN,
        3: BirthType.TRIPLET,
        4: BirthType.QUADRUPLET,
    }.get(len(kids))

    # Tags are unique per farm. Preserve the readable "<doe>-K<n>" when free,
    # then use a cryptographically unpredictable bounded fallback. A sequential
    # suffix loop lets an attacker pre-fill 50,000 tags and force 50,000 round
    # trips while the pregnancy/doe locks are held.
    assigned_tags: set[str] = set()

    def _fit_tag(base: str, suffix: str = "") -> str:
        """Fit a generated base and any collision suffix in VARCHAR(50)."""
        return f"{base[: MAX_ANIMAL_TAG_LENGTH - len(suffix)]}{suffix}"

    async def exists(candidate: str) -> bool:
        if await _tag_exists(db, farm.id, candidate):
            return True
        return (
            await db.execute(
                select(KidEntry.id).where(
                    KidEntry.farm_id == farm.id,
                    KidEntry.tag == candidate,
                )
            )
        ).scalar_one_or_none() is not None

    async def _unique_tag(base: str) -> str:
        readable = _fit_tag(base)
        if readable not in assigned_tags and not await exists(readable):
            assigned_tags.add(readable)
            return readable
        for _attempt in range(4):
            suffix = f"-A{secrets.token_hex(6)}"
            candidate = _fit_tag(base, suffix)
            if candidate in assigned_tags:
                continue
            if not await exists(candidate):
                assigned_tags.add(candidate)
                return candidate
        raise ValueError("Could not allocate a unique kid tag; retry the kidding request")

    # Live-born kids without colostral ET protection: each gets its ET at 7
    # days old (below, after the leftover sweep).
    unprotected_kids: list[Animal] = []
    for kid in kids:
        if kid["tag_is_explicit"]:
            tag = kid["tag"]
            if len(tag) > MAX_ANIMAL_TAG_LENGTH:
                raise ValueError(f"Kid tags cannot exceed {MAX_ANIMAL_TAG_LENGTH} characters")
            if is_reserved_batch_tag(tag):
                # The router refuses it first; the service holds the same
                # namespace reservation (ui-bug-05) for any other caller.
                raise InputShapeError(TAG_RESERVED_DETAIL)
            if tag in assigned_tags or await exists(tag):
                raise ValueError("A kid tag already exists in this farm")
            assigned_tags.add(tag)
        else:
            tag = await _unique_tag(kid["tag"])

        entry = KidEntry(
            farm_id=farm.id,
            kidding_record_id=record.id,
            tag=tag or None,
            sex=kid["sex"],
            birth_weight=kid["birth_weight"],
            status=kid["status"],
            mortality_reported_at=kid["mortality_reported_at"],
            colostrum_within_2h=kid["colostrum_within_2h"],
            navel_dipped=kid["navel_dipped"],
            dam_rejected=kid["dam_rejected"],
            colostral_et_protected=(
                None
                if kid["status"] == KidStatus.STILLBORN.value
                else colostral_et_protected(
                    facts,
                    colostrum_within_2h=kid["colostrum_within_2h"],
                    dam_rejected=kid["dam_rejected"],
                )
            ),
        )
        db.add(entry)
        await db.flush()
        # DIED is a neonatal mortality after a live birth, not a stillbirth:
        # retain an Animal record in DEAD state for lineage and mortality
        # traceability, while keeping it out of the active herd.
        if kid["status"] != KidStatus.STILLBORN.value:
            # Kids stay with the doe in RECOVERY until weaning (in quarantine
            # while she is there, breeding-01).
            born_bucket = Bucket.QUARANTINE.value if in_quarantine else Bucket.RECOVERY.value
            animal = Animal(
                farm_id=farm.id,
                tag_number=tag,
                sex=kid["sex"],
                breed=doe.breed,
                source=AnimalSource.BORN.value,
                date_of_birth=kidding_date,
                birth_type=birth_type.value if birth_type else None,
                dam_id=doe.id,
                sire_id=br.buck_id,
                birth_weight=kid["birth_weight"],
                current_bucket=born_bucket,
                status=(
                    AnimalStatus.ACTIVE.value
                    if kid["status"] == KidStatus.ALIVE.value
                    else AnimalStatus.DEAD.value
                ),
                status_date=(
                    kid["mortality_reported_at"] if kid["status"] == KidStatus.DIED.value else None
                ),
                status_notes=(
                    "Neonatal mortality recorded" if kid["status"] == KidStatus.DIED.value else None
                ),
                mortality_reported_at=kid["mortality_reported_at"],
            )
            db.add(animal)
            await db.flush()
            db.add(
                BucketMove(
                    animal_id=animal.id,
                    from_bucket=None,
                    to_bucket=born_bucket,
                    effective_date=kidding_date,
                    reason="Born",
                    created_by_id=created_by_id,
                )
            )
            entry.animal_id = animal.id
            if kid["status"] == KidStatus.ALIVE.value and entry.colostral_et_protected is False:
                unprotected_kids.append(animal)

    # Doe goes to RECOVERY (fresh pen) whether she was in DELIVERY or still
    # in PREGNANCY_LATE. A doe still in quarantine stays there with her kids
    # until her batch's release (breeding-01).
    if not in_quarantine:
        move_animal(
            db,
            doe,
            Bucket.RECOVERY.value,
            "Kidded",
            created_by_id=created_by_id,
            context="kidding",
            reference_date=kidding_date,
            # Delivery is an authoritative lifecycle fact. A hold remains
            # active, but it must not leave the doe classified as pregnant
            # after delivery.
            allow_restricted_reclassification=True,
        )

    # Locked + re-checked like the leftover skip below: a concurrent user-skip
    # of the KIDDING_DUE duty (the skip endpoint allows form-linked duties)
    # must survive — never flip a committed SKIPPED back to DONE.
    for task in await _pending_tasks_for(
        db,
        farm.id,
        for_update=True,
        breeding_record_id=br.id,
        category=TaskCategory.KIDDING_DUE.value,
    ):
        if task.status == TaskStatus.PENDING.value:
            task.status = TaskStatus.DONE.value
            task.completed_by_id = created_by_id
            task.completed_at = utcnow()
            _clear_task_rejection(task)
    # Flush before the leftover query: sessions run autoflush=False, so this
    # keeps the DB row in step with the DONE stamped above (the re-check under
    # the lock below is the actual guard against clobbering it back to SKIPPED).
    await db.flush()
    # Leftover pre-kidding tasks (ET+TT vaccine, move to DELIVERY) are moot
    # once she has kidded — skip them so they don't linger as overdue noise.
    # Locked + re-checked like skip_pending_tasks_for_animal: a concurrently
    # committed completion must survive. kidding-litter-and-colostrum: what she
    # still owes of a pre-kidding ET + TT dose is a new duty after kidding + 14
    # (_add_owed_doses_after_kidding, below), never the old one re-dated.
    pre_kidding_dose_pending = False
    for task in await _pending_tasks_for(db, farm.id, for_update=True, breeding_record_id=br.id):
        if task.status == TaskStatus.PENDING.value:
            if task.category == TaskCategory.VACCINE.value and {
                ET_TEMPLATE,
                TETANUS_TEMPLATE,
            } & set(programmes_given_by_task(task.title, task.category)):
                pre_kidding_dose_pending = True
            task.status = TaskStatus.SKIPPED.value
            task.skipped_by_id = None
            task.skipped_at = utcnow()
            task.skip_reason = "Kidding recorded; remaining pregnancy duty no longer applies"
            _clear_task_rejection(task)

    if alive_count:
        await _add_task(
            db,
            farm.id,
            f"Wean kids of {doe.tag_number}; doe → RESTING",
            kidding_date + timedelta(days=profile.weaning_days),
            TaskCategory.WEANING,
            animal_id=doe.id,
            breeding_record_id=br.id,
            title_key="wean_kids",
            title_args={
                "tag": doe.tag_number,
                "due_date": (kidding_date + timedelta(days=profile.weaning_days)).isoformat(),
            },
        )
    else:
        mortality_dates = [
            kid["mortality_reported_at"]
            for kid in kids
            if kid["status"] == KidStatus.DIED.value and kid["mortality_reported_at"] is not None
        ]
        recovery_anchor = max([kidding_date, *mortality_dates])
        await _add_task(
            db,
            farm.id,
            f"Move {doe.tag_number} to RESTING after postpartum recovery",
            recovery_anchor + timedelta(days=profile.postpartum_recovery_days),
            TaskCategory.BUCKET_MOVE,
            animal_id=doe.id,
            breeding_record_id=br.id,
            title_key="move_to_resting",
            title_args={
                "tag": doe.tag_number,
                "due_date": (
                    recovery_anchor + timedelta(days=profile.postpartum_recovery_days)
                ).isoformat(),
            },
        )
        # Register Q14 and the lactation row: no kid suckles her, so her udder
        # is checked every day while she dries off.
        await add_dry_off_udder_checks(db, farm.id, doe, br.id, recovery_anchor + timedelta(days=1))
    # Husbandry standards: the fresh doe gets a next-day dam check (HEALTH_CHECK
    # auto-routes to the farm's VET preset role) and the kidding stall a
    # cleanout; a litter that missed colostrum or was rejected by the dam needs
    # hands-on support on the same schedule. Added only after the leftover-skip
    # sweep above — that sweep closes every still-pending duty linked to this
    # breeding, so these must join the session after it, never before.
    postpartum_due = kidding_date + timedelta(days=profile.postpartum_care_lead_days)
    await _add_task(
        db,
        farm.id,
        f"Post-kidding dam check: {doe.tag_number} — placenta passed? "
        "udder/mastitis check, warm water, light feed, clean hindquarters",
        postpartum_due,
        TaskCategory.HEALTH_CHECK,
        animal_id=doe.id,
        breeding_record_id=br.id,
        title_key="post_kidding_dam_check",
        title_args={"tag": doe.tag_number, "due_date": postpartum_due.isoformat()},
    )
    await _add_task(
        db,
        farm.id,
        f"Clean & disinfect kidding stall: {doe.tag_number} — "
        "remove soiled bedding, disinfect, re-bed dry",
        postpartum_due,
        TaskCategory.CLEANING,
        animal_id=doe.id,
        breeding_record_id=br.id,
        title_key="kidding_stall_cleanout",
        title_args={"tag": doe.tag_number, "due_date": postpartum_due.isoformat()},
    )
    if any(
        kid["status"] == KidStatus.ALIVE.value
        and (kid["dam_rejected"] or kid["colostrum_within_2h"] is False)
        for kid in kids
    ):
        await _add_task(
            db,
            farm.id,
            f"Kid support: bottle-feed / colostrum replacer for {doe.tag_number}'s litter",
            postpartum_due,
            TaskCategory.HEALTH_CHECK,
            animal_id=doe.id,
            breeding_record_id=br.id,
            title_key="kid_support",
            title_args={"tag": doe.tag_number, "due_date": postpartum_due.isoformat()},
        )
    if alive_count:
        # Early-life parasite checks for the litter (health-03), with the
        # register's fixed rules (LITTER-CHECKS): the day-28 check's drug is
        # given on signs or by the problem-window rule, never by the calendar
        # alone, and the weaning drench follows the pooled count. A new
        # litter has no case of its own; another litter's case puts it in a
        # problem window while it is young enough for toltrazuril today.
        coccidiosis_due = kidding_date + timedelta(days=KID_COCCIDIOSIS_CHECK_DAY)
        await lock_coccidiosis_window(db, farm.id)
        toltrazuril = await in_coccidiosis_problem_window(
            db,
            farm.id,
            kidding_id=record.id,
            kidding_date=kidding_date,
            confirmed_on=None,
            on=today(farm.timezone),
        )
        await _add_task(
            db,
            farm.id,
            coccidiosis_check_title(doe.tag_number, toltrazuril=toltrazuril),
            coccidiosis_due,
            TaskCategory.HEALTH_CHECK,
            breeding_record_id=br.id,
            title_key=KID_COCCIDIOSIS_CHECK_KEY,
            title_args={
                "tag": doe.tag_number,
                "due_date": coccidiosis_due.isoformat(),
                **({"toltrazuril": True} if toltrazuril else {}),
            },
        )
        weaning_due = kidding_date + timedelta(days=profile.weaning_days)
        await _add_task(
            db,
            farm.id,
            _fit_tag_title(
                "Weaning parasite check: ",
                doe.tag_number,
                "'s kids — FAMACHA every kid, pooled dung sample for worm eggs and "
                f"coccidia; {KID_WEANING_EPG_TREAT_ALL:,}+ eggs/g: deworm every kid, "
                "else only FAMACHA 3+; coccidia as at 4 weeks",
            ),
            weaning_due,
            TaskCategory.HEALTH_CHECK,
            breeding_record_id=br.id,
            title_key=KID_WEANING_PARASITE_CHECK_KEY,
            title_args={"tag": doe.tag_number, "due_date": weaning_due.isoformat()},
        )
    # kidding-litter-and-colostrum (register Q6): a live kid without colostral
    # ET protection gets ET at 7 days old, from a duty of its own.
    for kid_animal in unprotected_kids:
        await add_kid_early_et_duty(db, farm.id, kid_animal, doe, br.id, kidding_date)
    # Register Q4 and H06-PARTIAL: the dose she still owes after kidding comes
    # at the first vaccination session from kidding + 14.
    await _add_owed_doses_after_kidding(
        db,
        farm,
        doe,
        br,
        kidding_date,
        facts,
        pre_kidding_dose_pending=pre_kidding_dose_pending,
        in_quarantine=in_quarantine,
    )
    if alive_count:
        # quarantine-v2 round B (R34 (4), R45 (4); OD-19 parts 5 and 6): a
        # kid of a goat kept for slaughter only, or born in the ward beside a
        # confirmed Johne's positive, is meat only from birth, as a kid born
        # before the result is (MEAT_ONLY_LITTER, services/bars). Repair 4:
        # whatever pen the doe is in by now, a late entry included.
        from .bars import settle_litter_bars

        await settle_litter_bars(db, doe, created_by_id)
    await db.flush()
    return record


def coccidiosis_check_title(tag: str, *, toltrazuril: bool) -> str:
    """The day-28 litter check's English title (LITTER-CHECKS). In a
    coccidiosis problem window (``toltrazuril``) each kid up to 6 weeks and
    20 kg not yet given a coccidiosis drug gets toltrazuril 20 mg/kg once at
    the check, without waiting for the sample (the pooled sample still goes);
    a scouring kid gets fluids, and amprolium when it was given no toltrazuril
    (older or heavier, or a check done late): the register's "toltrazuril to
    6 weeks/20 kg, else amprolium". The fixed suffix leaves 16 characters for
    the tag; the board renders the full tag from the title key."""
    if toltrazuril:
        return _fit_tag_title(
            "Kid coccidiosis check: ",
            tag,
            "'s litter at 4 weeks — problem window: toltrazuril 20 mg/kg once, kids to "
            f"{TOLTRAZURIL_MAX_AGE_DAYS // 7} weeks/{TOLTRAZURIL_MAX_WEIGHT_KG} kg not yet "
            "treated; pooled dung; scours: fluids, amprolium if no toltrazuril",
        )
    return _fit_tag_title(
        "Kid coccidiosis check: ",
        tag,
        "'s litter at 4 weeks — pooled kid dung for oocysts; watery/bloody scours: "
        f"coccidiosis drug + fluids today; {KID_OPG_RECHECK:,}+/g, no scours: "
        f"new bedding, recount in {KID_OPG_RECOUNT_DAYS} days",
    )


async def add_kid_early_et_duty(
    db: AsyncSession,
    farm_id: int,
    kid: Animal,
    dam: Animal,
    breeding_record_id: int | None,
    born: date,
    *,
    due: date | None = None,
) -> Task:
    """A kid's ET at 7 days old (register Q6): one VACCINE duty for the kid,
    linked to its litter's pregnancy, due ``due`` (the 7th day by default;
    a void that took away the kid's only early dose asks it again from the
    void day: reissue_kid_early_et_duty). Its record, like any record of the
    kid's first ET dose, is stored with its booster dated
    KID_EARLY_ET_BOOSTER_DAYS later (kid_early_et_first_doses), which makes
    the two doses the kid's early course."""
    if due is None:
        due = born + timedelta(days=KID_ET_UNPROTECTED_DAM_DAY)
    return await _add_task(
        db,
        farm_id,
        _fit_tag_title(
            f"{KID_EARLY_ET_TITLE}: ",
            kid.tag_number,
            f" ({dam.tag_number[:50]}'s litter), {KID_ET_UNPROTECTED_DAM_DAY} days old — "
            f"2 ml under the skin; booster dated {KID_EARLY_ET_BOOSTER_DAYS} days later",
        ),
        due,
        TaskCategory.VACCINE,
        animal_id=kid.id,
        breeding_record_id=breeding_record_id,
        title_key=KID_EARLY_ET_KEY,
        title_args={
            "tag": kid.tag_number,
            "dam_tag": dam.tag_number,
            "due_date": due.isoformat(),
        },
    )


async def add_dry_off_udder_checks(
    db: AsyncSession,
    farm_id: int,
    dam: Animal,
    breeding_record_id: int | None,
    first_day: date,
) -> None:
    """A daily udder check for DRY_OFF_UDDER_CHECK_DAYS days from
    ``first_day`` for a dam left with no live kid (register Q14 and the
    lactation row): one HEALTH_CHECK duty a day, like the kidding watch. A
    day that already has its check for this pregnancy is not added twice."""
    existing = set(
        (
            await db.execute(
                select(Task.due_date).where(
                    Task.farm_id == farm_id,
                    Task.animal_id == dam.id,
                    Task.breeding_record_id == breeding_record_id,
                    Task.title_key == DRY_OFF_UDDER_CHECK_KEY,
                )
            )
        ).scalars()
    )
    for day in range(1, DRY_OFF_UDDER_CHECK_DAYS + 1):
        due = first_day + timedelta(days=day - 1)
        if due in existing:
            continue
        await _add_task(
            db,
            farm_id,
            _fit_tag_title(
                "Drying-off udder check: ",
                dam.tag_number,
                f", day {day} of {DRY_OFF_UDDER_CHECK_DAYS} — no kid suckles her: feel both "
                "halves for warmth, hardness or swelling, look for clots; any of these: tell "
                "the vet today",
            ),
            due,
            TaskCategory.HEALTH_CHECK,
            animal_id=dam.id,
            breeding_record_id=breeding_record_id,
            title_key=DRY_OFF_UDDER_CHECK_KEY,
            title_args={
                "tag": dam.tag_number,
                "day": day,
                "days": DRY_OFF_UDDER_CHECK_DAYS,
                "due_date": due.isoformat(),
            },
        )


async def _batch_gives_et_pending(
    db: AsyncSession, farm: Farm, doe: Animal, *, tetanus: bool = False
) -> bool:
    """A PENDING step of her purchase batch will give her ET (``tetanus``:
    her tetanus with it, a combined ET + TT step that is no follow-up): it is
    her dose, so nothing else asks for one. quarantine-v2 round A, repair 1
    (INV8, I3): the step must list her by the one list rule and the one
    deferral rule must not defer her, both on the step's own dose day
    (quarantine_steps.steps_listing), so another goat's catch-up, a booster
    she is not due, or a step that falls in her quiet period after this
    kidding never stands in for her own dose. Called after the kidding is
    flushed (the rule reads it)."""
    from .quarantine_steps import steps_listing

    if doe.purchase_batch_id is None:
        return False
    await db.flush()
    found = await steps_listing(
        db,
        doe,
        today=today(farm.timezone),
        programme=TETANUS_TEMPLATE if tetanus else ET_TEMPLATE,
        combined_only=tetanus,
    )
    return bool(found)


async def _add_owed_doses_after_kidding(
    db: AsyncSession,
    farm: Farm,
    doe: Animal,
    br: BreedingRecord,
    kidding_date: date,
    facts: DamVaccineFacts,
    *,
    pre_kidding_dose_pending: bool,
    in_quarantine: bool,
) -> None:
    """The dose a dam owes after her kidding (register Q4, H06-PARTIAL and
    the pregnancy programme's "Kidding + 14"), due at the first vaccination
    session (the 1st or the 15th) on or after kidding +
    POSTPARTUM_VACCINE_DELAY_DAYS: no vaccine is given from 14 days before
    her expected kidding date to 14 days after kidding.

    * Her ET course is not complete (vaccine_course.course_complete_at_kidding:
      she was not primed on EKD-44 and completed no course since): one ET +
      TT dose (POST_KIDDING_ET_TT_KEY). It is her
      course's second dose when her one dose was given in pregnancy, or primes
      her again; the monthly ET booster round asks for the next one. A dam
      still in her purchase quarantine whose batch has a pending ET-giving
      step that will dose her (it lists her and does not defer her on its own
      dose day: _batch_gives_et_pending) gets that dose from it instead.
    * Her course is current and a dose in her pre-kidding window boosted it,
      but no tetanus was given in that window while a pre-kidding ET + TT
      duty was still open at kidding (the vial's tetanus half was not
      given, H06-PARTIAL): one tetanus dose (POST_KIDDING_TT_KEY,
      add_post_kidding_tt_duty).
    * Otherwise nothing: a primed doe's missed pre-kidding dose waits for her
      next ET round (register H06-PARTIAL), and her kids are unprotected
      (their day-7 ET).

    A dose of the vaccine recorded any other way closes the duty
    (close_answered_kidding_doses); an ET-only answer to her ET + TT leaves
    the tetanus owed the same way (H06-PARTIAL).
    """
    session = next_vaccination_session(kidding_date + timedelta(days=POSTPARTUM_VACCINE_DELAY_DAYS))
    args: dict[str, object] = {
        "tag": doe.tag_number,
        "kidding_date": kidding_date.isoformat(),
        "due_date": session.isoformat(),
    }
    if not facts.et_primed:
        if in_quarantine and await _batch_gives_et_pending(db, farm, doe):
            return
        await _add_task(
            db,
            farm.id,
            _fit_tag_title(
                f"{POST_KIDDING_ET_TT_TITLE}: ",
                doe.tag_number,
                " — her ET course is not complete: one ET + TT dose, 2 ml under the skin",
            ),
            session,
            TaskCategory.VACCINE,
            animal_id=doe.id,
            breeding_record_id=br.id,
            title_key=POST_KIDDING_ET_TT_KEY,
            title_args=args,
        )
        return
    if facts.et_boosted and not facts.tt_in_window and pre_kidding_dose_pending:
        if in_quarantine and await _batch_gives_et_pending(db, farm, doe, tetanus=True):
            return
        await add_post_kidding_tt_duty(
            db,
            farm.id,
            dam=doe,
            breeding_record_id=br.id,
            kidding_date=kidding_date,
            due=session,
        )


def post_kidding_tt_title(tag: str) -> str:
    """The English title of a dam's tetanus owed after kidding (register
    H06-PARTIAL): her pre-kidding dose, or her answer to her ET + TT after
    kidding, gave ET without tetanus. The protocol phrase is
    POST_KIDDING_TT_TITLE, so the duty is a tetanus dose
    (health.template_names_for_task) whatever the tag."""
    return _fit_tag_title(
        f"{POST_KIDDING_TT_TITLE}: ",
        tag,
        " — she had ET without tetanus: tetanus toxoid if in stock, else her next ET + TT",
    )


async def add_post_kidding_tt_duty(
    db: AsyncSession,
    farm_id: int,
    *,
    dam: Animal,
    breeding_record_id: int | None,
    kidding_date: date,
    due: date,
) -> Task | None:
    """The tetanus a dam owes after her kidding on ``kidding_date``, due
    ``due`` (register H06-PARTIAL: with one vaccine of ET + TT given, the
    missing one becomes a follow-up). One PENDING duty per dam and pregnancy:
    None when she already has it."""
    if (
        await db.execute(
            select(Task.id).where(
                Task.farm_id == farm_id,
                Task.animal_id == dam.id,
                Task.breeding_record_id == breeding_record_id,
                Task.title_key == POST_KIDDING_TT_KEY,
                Task.status == TaskStatus.PENDING.value,
            )
        )
    ).first() is not None:
        return None
    task = await _add_task(
        db,
        farm_id,
        post_kidding_tt_title(dam.tag_number),
        due,
        TaskCategory.VACCINE,
        animal_id=dam.id,
        breeding_record_id=breeding_record_id,
        title_key=POST_KIDDING_TT_KEY,
        title_args={
            "tag": dam.tag_number,
            "kidding_date": kidding_date.isoformat(),
            "due_date": due.isoformat(),
        },
    )
    await db.flush()
    return task


async def lock_coccidiosis_window(db: AsyncSession, farm_id: int) -> None:
    """Take the farm's coccidiosis-window lock for this transaction
    (COCCIDIOSIS_WINDOW_LOCK_NAMESPACE)."""
    await db.execute(
        select(
            func.pg_advisory_xact_lock(literal(COCCIDIOSIS_WINDOW_LOCK_NAMESPACE), literal(farm_id))
        )
    )


def _problem_window_clause(kidding_date: date, *, own_kidding_id: int) -> ColumnElement[bool]:
    """Another litter (any kidding record but ``own_kidding_id``) with
    confirmed coccidiosis puts ``kidding_date`` in its problem window: kidded
    within COCCIDIOSIS_PROBLEM_WINDOW_DAYS of it, or of the same day a year
    earlier (the window's next year)."""
    span = timedelta(days=COCCIDIOSIS_PROBLEM_WINDOW_DAYS)
    year_before = add_months(kidding_date, -12)
    return and_(
        KiddingRecord.id != own_kidding_id,
        KiddingRecord.coccidiosis_confirmed_on.is_not(None),
        or_(
            KiddingRecord.date.between(kidding_date - span, kidding_date + span),
            KiddingRecord.date.between(year_before - span, year_before + span),
        ),
    )


async def in_coccidiosis_problem_window(
    db: AsyncSession,
    farm_id: int,
    *,
    kidding_id: int,
    kidding_date: date,
    confirmed_on: date | None,
    on: date,
) -> bool:
    """The litter of kidding record ``kidding_id`` (kidded on
    ``kidding_date``, its own case confirmed on ``confirmed_on`` or never)
    gets the per-kid toltrazuril at its day-28 check, judged on ``on``
    (LITTER-CHECKS: "toltrazuril at day 28 for its remaining litters";
    toltrazuril only up to 6 weeks and 20 kg):

    * a litter more than TOLTRAZURIL_MAX_AGE_DAYS old on ``on`` keeps the
      sample rule: its kids are past toltrazuril's age (a scouring kid gets
      amprolium by the scours rule);
    * a case litter keeps the sample rule, its kids were treated with the pen
      on confirmation, unless the case came before they were
      KID_SCOURS_COCCIDIOSTAT_MIN_AGE_DAYS old (below the pen treatment's
      floor), when its untreated kids get the toltrazuril too;
    * any other litter gets it when another litter's confirmed case lies in
      its window, this year or the same window a year earlier
      (_problem_window_clause).
    """
    if (on - kidding_date).days > TOLTRAZURIL_MAX_AGE_DAYS:
        return False
    if confirmed_on is not None:
        return (confirmed_on - kidding_date).days < KID_SCOURS_COCCIDIOSTAT_MIN_AGE_DAYS
    return (
        await db.execute(
            select(KiddingRecord.id)
            .where(
                KiddingRecord.farm_id == farm_id,
                _problem_window_clause(kidding_date, own_kidding_id=kidding_id),
            )
            .limit(1)
        )
    ).first() is not None


async def refresh_coccidiosis_problem_window(db: AsyncSession, farm_id: int, *, on: date) -> int:
    """Re-judge every PENDING day-28 litter check of the farm on ``on`` (the
    farm's business day) against the farm's coccidiosis confirmations, after
    one is recorded or withdrawn (in_coccidiosis_problem_window: another
    litter's case, the litter's own case before 3 weeks, its age today). A
    check now in a problem window states the per-kid toltrazuril; one no
    longer in one goes back to the sample rule. DONE and SKIPPED checks, and
    the weaning checks, are never touched. Returns how many checks changed.
    The caller holds the confirmed litter's kidding record lock; the checks
    are locked in id order."""
    checks = list(
        (
            await db.execute(
                select(
                    Task,
                    KiddingRecord.id,
                    KiddingRecord.date,
                    KiddingRecord.coccidiosis_confirmed_on,
                )
                .join(
                    KiddingRecord,
                    and_(
                        KiddingRecord.breeding_record_id == Task.breeding_record_id,
                        KiddingRecord.farm_id == Task.farm_id,
                    ),
                )
                .where(
                    Task.farm_id == farm_id,
                    Task.status == TaskStatus.PENDING.value,
                    Task.title_key == KID_COCCIDIOSIS_CHECK_KEY,
                    Task.animal_id.is_(None),
                )
                .order_by(Task.id)
                .with_for_update(of=Task)
            )
        ).all()
    )
    changed = 0
    for check, kidding_id, kidding_date, confirmed_on in checks:
        if check.status != TaskStatus.PENDING.value:
            continue
        toltrazuril = await in_coccidiosis_problem_window(
            db,
            farm_id,
            kidding_id=int(kidding_id),
            kidding_date=kidding_date,
            confirmed_on=confirmed_on,
            on=on,
        )
        if bool((check.title_args or {}).get("toltrazuril")) == toltrazuril:
            continue
        args = {
            key: value for key, value in (check.title_args or {}).items() if key != "toltrazuril"
        }
        if toltrazuril:
            args["toltrazuril"] = True
        check.title_args = args
        tag = str(args.get("tag") or "")
        check.title = coccidiosis_check_title(tag, toltrazuril=toltrazuril)
        changed += 1
    await db.flush()
    return changed


async def set_litter_coccidiosis(
    db: AsyncSession,
    farm_id: int,
    kidding: KiddingRecord,
    confirmed_on: date | None,
    *,
    recorded_by_id: int | None,
    on: date,
) -> int:
    """Record (or, with None, withdraw) coccidiosis confirmed in ``kidding``'s
    litter on ``confirmed_on`` (LITTER-CHECKS: scours with oocysts, or a
    post-mortem), then re-judge the farm's pending day-28 checks on ``on``,
    the farm's business day (refresh_coccidiosis_problem_window): the window's
    other litters get the per-kid toltrazuril, the litter's own check keeps
    the sample rule unless its kids were under 3 weeks old on
    ``confirmed_on``, and a litter past 6 weeks old keeps it. The caller
    holds the kidding record's lock and has checked the date (on or after the
    kidding, not in the future). Returns how many checks changed."""
    await lock_coccidiosis_window(db, farm_id)
    kidding.coccidiosis_confirmed_on = confirmed_on
    if confirmed_on is None:
        kidding.coccidiosis_recorded_by_id = None
        kidding.coccidiosis_recorded_at = None
    else:
        kidding.coccidiosis_recorded_by_id = recorded_by_id
        kidding.coccidiosis_recorded_at = utcnow()
    await db.flush()
    return await refresh_coccidiosis_problem_window(db, farm_id, on=on)


def _all_doses(programme: ProgrammeEvidence | None) -> list[DoseRecord]:
    """Every dose a programme's evidence holds, its primary included, once
    each, oldest first."""
    if programme is None:
        return []
    by_id = {dose.event_id: dose for dose in programme.doses}
    if programme.primary is not None:
        by_id.setdefault(programme.primary.event_id, programme.primary)
    return sorted(by_id.values(), key=lambda dose: (dose.event_date, dose.event_id))


async def _et_template(db: AsyncSession) -> VaccineTemplate | None:
    return (
        await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == ET_TEMPLATE))
    ).scalar_one_or_none()


async def schedule_kid_early_et_booster(
    db: AsyncSession,
    farm_id: int,
    kid: Animal,
    *,
    dose_date: date,
    booster_on: date,
    breeding_record_id: int | None,
    on: date,
) -> Task | None:
    """The booster of a kid's early ET dose as a duty of its own, while the kid
    is still in its dam's purchase quarantine on its date (register Q6: "a
    second litter duty at day 35 if still in quarantine"). Called for every
    record of the kid's first ET dose, or a copy of it, that carries a dated
    next-due (``booster_on``, the booster's date; kid_early_et_first_doses),
    however it was recorded, and by a void that re-points the booster to a
    surviving copy. A kid that will have left quarantine by then (its dam's
    batch release is due on or before it) gets its booster from the monthly
    ET booster round like any kid, and so does one whose release is not
    pending. One PENDING booster duty per kid; and none once the kid has a
    live ET dose dated BOOSTER_COUNT_MIN_DAYS or more after ``dose_date``
    (up to ``on``, the farm's business day): its booster is already on
    record (a late copy of the first dose, or a first dose backdated after
    the booster). The caller holds the kid's lock. Returns the duty, or
    None."""
    if kid.current_bucket != Bucket.QUARANTINE.value or kid.dam_id is None:
        return None
    dam = await db.get(Animal, kid.dam_id)
    if dam is None or dam.purchase_batch_id is None:
        return None
    release_due = await pending_batch_release_date(db, farm_id, dam.purchase_batch_id)
    if release_due is None or release_due <= booster_on:
        return None
    if (
        await db.execute(
            select(Task.id).where(
                Task.farm_id == farm_id,
                Task.animal_id == kid.id,
                Task.title_key == KID_EARLY_ET_BOOSTER_KEY,
                Task.status == TaskStatus.PENDING.value,
            )
        )
    ).first() is not None:
        return None
    et = await _et_template(db)
    if et is not None:
        given = _all_doses(
            (await load_dose_evidence(db, farm_id, [kid.id], [et], upto=on))
            .get(kid.id, {})
            .get(et.id)
        )
        if any((dose.event_date - dose_date).days >= BOOSTER_COUNT_MIN_DAYS for dose in given):
            return None
    return await _add_task(
        db,
        farm_id,
        _fit_tag_title(
            f"{KID_EARLY_ET_BOOSTER_TITLE}: ",
            kid.tag_number,
            f" ({dam.tag_number[:50]}'s litter), first dose {dose_date.isoformat()} — "
            "2 ml under the skin",
        ),
        booster_on,
        TaskCategory.VACCINE,
        animal_id=kid.id,
        breeding_record_id=breeding_record_id,
        title_key=KID_EARLY_ET_BOOSTER_KEY,
        title_args={
            "tag": kid.tag_number,
            "dam_tag": dam.tag_number,
            "dose_date": dose_date.isoformat(),
            "due_date": booster_on.isoformat(),
        },
    )


async def pending_kidding_dose_task_ids(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int]
) -> list[int]:
    """The PENDING kidding vaccine duties (KIDDING_VACCINE_DUTY_KEYS) of these
    animals: the record route locks them with its other duties in one
    ascending-id pass, before close_answered_kidding_doses reads them, and a
    void of an ET dose locks them the same way (services/health_void)."""
    if not animal_ids:
        return []
    return [
        int(task_id)
        for task_id in (
            await db.execute(
                select(Task.id).where(
                    Task.farm_id == farm_id,
                    Task.animal_id.in_(sorted(set(animal_ids))),
                    Task.status == TaskStatus.PENDING.value,
                    Task.category == TaskCategory.VACCINE.value,
                    Task.title_key.in_(sorted(KIDDING_VACCINE_DUTY_KEYS)),
                )
            )
        ).scalars()
    ]


@dataclass(frozen=True)
class KidEarlyEtDose:
    """A colostrally unprotected kid's first ET dose, or a copy of it, in a
    record being written (register Q6): its litter's pregnancy, and the
    next-due the record stores for it (None: the date the record gave
    stands, kid_early_et_first_doses)."""

    animal_id: int
    breeding_record_id: int | None
    override: NextDueOverride | None


async def _unprotected_kid_litters(
    db: AsyncSession, farm_id: int, animal_ids: Collection[int]
) -> dict[int, int | None]:
    """The animals among ``animal_ids`` whose kidding stored no colostral ET
    protection (KidEntry.colostral_et_protected False): {animal id, its
    litter's breeding record id}. An animal with no stored flag (NULL, or
    entered without a kidding record) is not one of them."""
    if not animal_ids:
        return {}
    return {
        int(animal_id): breeding_record_id
        for animal_id, breeding_record_id in (
            await db.execute(
                select(KidEntry.animal_id, KiddingRecord.breeding_record_id)
                .join(
                    KiddingRecord,
                    and_(
                        KiddingRecord.id == KidEntry.kidding_record_id,
                        KiddingRecord.farm_id == KidEntry.farm_id,
                    ),
                )
                .where(
                    KidEntry.farm_id == farm_id,
                    KidEntry.animal_id.in_(sorted(set(animal_ids))),
                    KidEntry.colostral_et_protected.is_(False),
                )
            )
        ).all()
        if animal_id is not None
    }


async def kid_early_et_first_doses(
    db: AsyncSession,
    farm_id: int,
    animals: Sequence[Animal],
    *,
    dose_date: date,
    event_type: str,
    template: VaccineTemplate | None,
    template_name: str | None,
    product_name: str,
    disease_target: str,
    given_next_due: date | None,
    given_authority: str,
    per_animal: bool,
) -> dict[int, KidEarlyEtDose]:
    """The kids of a record about to be written whose dose is their early ET
    course's first dose (register Q6: a kid without colostral ET protection
    has ET at 7 days with its booster dated 28 days later, and skips the
    2-month ET step), on every path: the kid's duty, its own page, a pen
    record, a round, after a skip or a void.

    A kid is one when its kidding stored no colostral protection
    (KidEntry.colostral_et_protected False), the record, as it will be
    stored, counts for Enterotoxaemia (ET) (health.record_programme_names,
    the closer's own evidence rule: an "ET + TT" vial filed under Tetanus is
    an ET dose too), and the dose falls below ET's valid window with no live
    ET dose of the kid 14 or more days before it
    (vaccine_course.starts_early_course: the first dose, or a copy of it
    entered twice or with a corrected date). Its override is the booster
    dated KID_EARLY_ET_BOOSTER_DAYS later on the farm protocol
    (KID_EARLY_ET_NEXT_DUE_AUTHORITY), linked to the record's schedule (its
    id and name, an inferred one included) or, with none, to ET; None when
    the record gives its own next-due date and either it is one animal's
    record (the user's or vet's explicit date) or that date is 14 to 42 days
    after the dose (a dated booster as it stands). The caller holds the
    animals' locks; nothing is written here. ``{animal id: KidEarlyEtDose}``.
    """
    if event_type != HealthEventType.VACCINE.value or not animals:
        return {}
    flagged = await _unprotected_kid_litters(db, farm_id, [animal.id for animal in animals])
    if not flagged:
        return {}
    templates = list((await db.execute(select(VaccineTemplate))).scalars())
    et = next((row for row in templates if row.name == ET_TEMPLATE), None)
    if et is None:
        return {}
    names = record_programme_names(
        linked=template.name if template is not None else None,
        event_type=event_type,
        schedule_template_name=template_name,
        product_name=product_name or None,
        disease_target=disease_target or None,
        programmes=templates,
        # A litter's kid is farm-born: its dose is never a seller's.
        seller_unverified=False,
    )
    if ET_TEMPLATE not in names:
        return {}
    windows = {
        animal.id: valid_dose_from(ET_TEMPLATE, et.first_dose_age_months, animal.effective_dob)
        for animal in animals
        if animal.id in flagged
    }
    below = sorted(
        animal_id
        for animal_id, valid_from in windows.items()
        if valid_from is not None and dose_date < valid_from
    )
    if not below:
        return {}
    evidence = await load_dose_evidence(db, farm_id, below, [et], upto=dose_date)
    keeps_given = given_next_due is not None and (
        per_animal or dated_booster_in_course_range(dose_date, given_next_due, given_authority)
    )
    found: dict[int, KidEarlyEtDose] = {}
    for animal_id in below:
        earlier = [dose.event_date for dose in _all_doses(evidence.get(animal_id, {}).get(et.id))]
        if not starts_early_course(
            dose_date, valid_from=windows[animal_id], earlier_dose_dates=earlier
        ):
            continue
        override = (
            None
            if keeps_given
            else NextDueOverride(
                next_due_date=dose_date + timedelta(days=KID_EARLY_ET_BOOSTER_DAYS),
                next_due_authority=KID_EARLY_ET_NEXT_DUE_AUTHORITY,
                schedule_template_id=template.id if template is not None else et.id,
                schedule_template_name=template.name if template is not None else et.name,
            )
        )
        found[animal_id] = KidEarlyEtDose(animal_id, flagged[animal_id], override)
    return found


def _task_arg_date(task: Task, name: str) -> date | None:
    """A date argument of a kidding duty (title_args), or None."""
    value = (task.title_args or {}).get(name)
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


async def close_answered_kidding_doses(
    db: AsyncSession,
    farm_id: int,
    doses: Sequence[tuple[int, date, frozenset[str]]],
    *,
    on: date,
    except_task_id: int | None = None,
    closed_at: datetime | None = None,
) -> list[Task]:
    """Close the kidding's vaccine duties (KIDDING_VACCINE_DUTY_KEYS) a dose
    recorded another way has answered: ``doses`` are (animal id, dose date,
    the programmes the record counts for). A herd round's or a camp's ET dose
    is the dose a kid's early-ET duty or a dam's after-kidding ET + TT asked
    for, so the duty no longer asks for a second one.

    * a kid's early ET: any ET dose dated on or after its birth;
    * its quarantine booster: an ET dose at least BOOSTER_COUNT_MIN_DAYS after
      the early dose (title_args.dose_date);
    * a dam's ET + TT after kidding: an ET dose dated on or after the
      kidding (title_args.kidding_date);
    * her tetanus after kidding: a tetanus dose dated on or after the kidding.

    A tetanus-only dose never closes the dam's ET + TT, nor an ET-only dose
    her tetanus. When an ET dose that gave no tetanus closes her ET + TT
    (an ET-only vial: register H06-PARTIAL, "the missing one becomes a
    follow-up"), she owes the tetanus after kidding (add_post_kidding_tt_duty)
    at the vaccination session on or after the later of the duty's date and
    the dose's, unless her tetanus was BOOSTED at the kidding
    (KiddingRecord.dam_tt_status; a lone tetanus dose in her window is a
    course still owing its second dose) or she has a live tetanus-containing
    dose dated on or after the kidding, up to ``on`` (the farm's business
    day: one recorded earlier with a later date counts).

    The duties are locked in id order (the caller holds the animals' locks)
    and completed attributed to nobody, like a herd round another record
    finished. ``except_task_id``: the duty the record was linked to, which
    the record route completes itself. Returns the duties closed.
    """
    by_animal: dict[int, list[tuple[date, frozenset[str]]]] = {}
    for animal_id, dose_date, programmes in doses:
        if programmes & {ET_TEMPLATE, TETANUS_TEMPLATE}:
            by_animal.setdefault(animal_id, []).append((dose_date, programmes))
    if not by_animal:
        return []
    duties = list(
        (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == farm_id,
                    Task.animal_id.in_(sorted(by_animal)),
                    Task.status == TaskStatus.PENDING.value,
                    Task.category == TaskCategory.VACCINE.value,
                    Task.title_key.in_(sorted(KIDDING_VACCINE_DUTY_KEYS)),
                    *([Task.id != except_task_id] if except_task_id is not None else []),
                )
                .order_by(Task.id)
                .with_for_update()
            )
        ).scalars()
    )
    closed: list[Task] = []
    # The dams' ET + TT duties an ET dose without tetanus closed, with the
    # latest such dose's date.
    tetanus_owed: list[tuple[Task, date]] = []
    for duty in duties:
        if duty.status != TaskStatus.PENDING.value or duty.animal_id is None:
            continue
        needed = ET_TEMPLATE if duty.title_key != POST_KIDDING_TT_KEY else TETANUS_TEMPLATE
        if duty.title_key == KID_EARLY_ET_BOOSTER_KEY:
            first = _task_arg_date(duty, "dose_date")
            floor = first + timedelta(days=BOOSTER_COUNT_MIN_DAYS) if first else None
        elif duty.title_key in (POST_KIDDING_ET_TT_KEY, POST_KIDDING_TT_KEY):
            floor = _task_arg_date(duty, "kidding_date")
        else:
            floor = None
        given = by_animal.get(duty.animal_id, [])
        answering = [
            dose_date
            for dose_date, programmes in given
            if needed in programmes and (floor is None or dose_date >= floor)
        ]
        if not answering:
            continue
        duty.status = TaskStatus.DONE.value
        duty.completed_by_id = None
        duty.completed_at = closed_at or utcnow()
        _clear_task_rejection(duty)
        closed.append(duty)
        if duty.title_key == POST_KIDDING_ET_TT_KEY and not any(
            TETANUS_TEMPLATE in programmes for _dose_date, programmes in given
        ):
            tetanus_owed.append((duty, max(answering)))
    await db.flush()
    for duty, answered_on in tetanus_owed:
        await _owe_tetanus_after_kidding(db, farm_id, duty, answered_on, on=on)
    return closed


async def _owe_tetanus_after_kidding(
    db: AsyncSession, farm_id: int, duty: Task, answered_on: date, *, on: date
) -> Task | None:
    """The dam whose ET + TT after kidding (``duty``) an ET dose without
    tetanus answered on ``answered_on`` owes the tetanus
    (close_answered_kidding_doses' rule), or nothing."""
    kidding_date = _task_arg_date(duty, "kidding_date")
    if kidding_date is None or duty.animal_id is None:
        return None
    if duty.breeding_record_id is not None:
        tt_status = (
            await db.execute(
                select(KiddingRecord.dam_tt_status).where(
                    KiddingRecord.farm_id == farm_id,
                    KiddingRecord.breeding_record_id == duty.breeding_record_id,
                )
            )
        ).scalar_one_or_none()
        if tt_status == DamVaccineStatus.BOOSTED.value:
            return None
    tetanus = (
        await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == TETANUS_TEMPLATE))
    ).scalar_one_or_none()
    if tetanus is not None:
        given = _all_doses(
            (await load_dose_evidence(db, farm_id, [duty.animal_id], [tetanus], upto=on))
            .get(duty.animal_id, {})
            .get(tetanus.id)
        )
        if any(dose.event_date >= kidding_date for dose in given):
            return None
    dam = await db.get(Animal, duty.animal_id)
    if dam is None:
        return None
    return await add_post_kidding_tt_duty(
        db,
        farm_id,
        dam=dam,
        breeding_record_id=duty.breeding_record_id,
        kidding_date=kidding_date,
        due=next_vaccination_session(max(duty.due_date, answered_on)),
    )


@dataclass(frozen=True)
class OrphanedKidBooster:
    """A kid's PENDING quarantine booster duty whose first dose
    (title_args.dose_date) no live ET dose of the kid stands on after a void,
    and the surviving copy of that first dose it moves to: (its date, its
    dated booster), or None."""

    task: Task
    survivor: tuple[date, date] | None


async def orphaned_kid_early_et_boosters(
    db: AsyncSession, farm_id: int, tasks: Sequence[Task], *, on: date
) -> list[OrphanedKidBooster]:
    """Among ``tasks`` (locked by the caller), the PENDING kid_early_et_booster
    duties whose first dose was voided: the kid has no live ET dose on their
    title_args.dose_date (load_dose_evidence up to ``on``). Each one's
    survivor is the latest live ET dose of the kid less than
    BOOSTER_COUNT_MIN_DAYS from that date that carries a dated booster 14 to
    42 days after it (a copy of the first dose, entered twice or with a
    corrected date: vaccine_course.starts_early_course), or None."""
    boosters = [
        task
        for task in tasks
        if task.status == TaskStatus.PENDING.value
        and task.title_key == KID_EARLY_ET_BOOSTER_KEY
        and task.animal_id is not None
    ]
    if not boosters:
        return []
    et = await _et_template(db)
    if et is None:
        return []
    kid_ids = sorted({kid_id for kid_id in (task.animal_id for task in boosters) if kid_id})
    evidence = await load_dose_evidence(db, farm_id, kid_ids, [et], upto=on)
    found: list[OrphanedKidBooster] = []
    for task in boosters:
        first = _task_arg_date(task, "dose_date")
        kid_id = task.animal_id
        if first is None or kid_id is None:
            continue
        given = _all_doses(evidence.get(kid_id, {}).get(et.id))
        if any(dose.event_date == first for dose in given):
            continue
        copies = [
            (dose.event_date, dose.event_id, dose.next_due_date)
            for dose in given
            if abs((dose.event_date - first).days) < BOOSTER_COUNT_MIN_DAYS
            and dose.next_due_date is not None
            and dated_booster_in_course_range(
                dose.event_date, dose.next_due_date, dose.next_due_authority
            )
        ]
        survivor: tuple[date, date] | None = None
        if copies:
            dose_on, _event_id, booster_on = max(copies, key=lambda copy: (copy[0], copy[1]))
            if booster_on is not None:
                survivor = (dose_on, booster_on)
        found.append(OrphanedKidBooster(task, survivor))
    return found


@dataclass(frozen=True)
class EarlyEtVoidStanding:
    """After a void, the colostrally unprotected kids below ET's valid window
    (register Q6): those its PENDING early-ET duty still asks (``pending``),
    and those with no live ET dose and no such duty, owed their 7-day ET
    (``owed``)."""

    pending: frozenset[int]
    owed: frozenset[int]


async def early_et_void_standing(
    db: AsyncSession, farm_id: int, animals: Sequence[Animal], *, on: date
) -> EarlyEtVoidStanding:
    """The void's ET step for these animals on ``on`` (the farm's business
    day; services/health_void.decide_void_doses): over the ACTIVE ones whose
    kidding stored no colostral ET protection and whose ET valid window opens
    after ``on``, the kids a PENDING kid_early_et duty asks, and the rest with
    no live ET dose (load_dose_evidence up to ``on``)."""
    active = [animal for animal in animals if animal.status == AnimalStatus.ACTIVE.value]
    flagged = await _unprotected_kid_litters(db, farm_id, [animal.id for animal in active])
    et = await _et_template(db) if flagged else None
    if et is None:
        return EarlyEtVoidStanding(frozenset(), frozenset())
    below: list[int] = []
    for animal in active:
        valid_from = valid_dose_from(ET_TEMPLATE, et.first_dose_age_months, animal.effective_dob)
        if animal.id in flagged and valid_from is not None and on < valid_from:
            below.append(animal.id)
    if not below:
        return EarlyEtVoidStanding(frozenset(), frozenset())
    pending = frozenset(
        int(animal_id)
        for animal_id in (
            await db.execute(
                select(Task.animal_id).where(
                    Task.farm_id == farm_id,
                    Task.animal_id.in_(below),
                    Task.status == TaskStatus.PENDING.value,
                    Task.category == TaskCategory.VACCINE.value,
                    Task.title_key == KID_EARLY_ET_KEY,
                )
            )
        ).scalars()
        if animal_id is not None
    )
    rest = [animal_id for animal_id in below if animal_id not in pending]
    evidence = await load_dose_evidence(db, farm_id, rest, [et], upto=on) if rest else {}
    owed = frozenset(
        animal_id for animal_id in rest if not _all_doses(evidence.get(animal_id, {}).get(et.id))
    )
    return EarlyEtVoidStanding(pending, owed)


async def reissue_kid_early_et_duty(
    db: AsyncSession, farm_id: int, kid: Animal, *, on: date
) -> Task | None:
    """A colostrally unprotected kid whose only early ET dose a void took
    away is owed its 7-day ET again (register Q6): its kid_early_et duty,
    due on the later of its 7th day and ``on`` (the void's business day),
    linked to its litter's pregnancy. None when its kidding or dam is not
    found."""
    litter = (
        await db.execute(
            select(KiddingRecord.breeding_record_id, KiddingRecord.doe_id)
            .join(
                KidEntry,
                and_(
                    KidEntry.kidding_record_id == KiddingRecord.id,
                    KidEntry.farm_id == KiddingRecord.farm_id,
                ),
            )
            .where(KidEntry.farm_id == farm_id, KidEntry.animal_id == kid.id)
            .limit(1)
        )
    ).one_or_none()
    born = kid.effective_dob
    if litter is None or born is None:
        return None
    dam = await db.get(Animal, litter.doe_id)
    if dam is None:
        return None
    return await add_kid_early_et_duty(
        db,
        farm_id,
        kid,
        dam,
        litter.breeding_record_id,
        born,
        due=max(born + timedelta(days=KID_ET_UNPROTECTED_DAM_DAY), on),
    )


async def skip_litter_checks_without_survivors(db: AsyncSession, farm: Farm, animal: Animal) -> int:
    """Skip a litter's pending early-life checks once its last kid leaves.

    Called when ``animal`` leaves the herd (death, sale or cull; the caller
    holds its row lock). A farm-born animal keeps its birth KidEntry for
    life, so this is a cheap no-op for adults: only a litter that still has
    a pending check is examined. The litter's kidding record is locked (the
    same sibling mutex replan_dam_after_last_kid_death takes) before asking
    whether any other kid of the litter is still ACTIVE, so two simultaneous
    final departures cannot each see the other kid and leave the checks.
    """
    breeding_record_id = (
        await db.execute(
            select(KiddingRecord.breeding_record_id)
            .join(KidEntry, KidEntry.kidding_record_id == KiddingRecord.id)
            .where(
                KidEntry.farm_id == farm.id,
                KidEntry.animal_id == animal.id,
                KiddingRecord.farm_id == farm.id,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if breeding_record_id is None:
        return 0

    litter_checks = (
        Task.farm_id == farm.id,
        Task.breeding_record_id == breeding_record_id,
        Task.status == TaskStatus.PENDING.value,
        Task.title_key.in_(KID_LITTER_CHECK_KEYS),
        Task.animal_id.is_(None),
    )
    if (await db.execute(select(Task.id).where(*litter_checks).limit(1))).first() is None:
        return 0
    kidding_id = (
        await db.execute(
            select(KiddingRecord.id)
            .where(
                KiddingRecord.farm_id == farm.id,
                KiddingRecord.breeding_record_id == breeding_record_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if kidding_id is None:
        return 0
    survivor = (
        await db.execute(
            select(Animal.id)
            .join(KidEntry, KidEntry.animal_id == Animal.id)
            .where(
                KidEntry.farm_id == farm.id,
                KidEntry.kidding_record_id == kidding_id,
                Animal.farm_id == farm.id,
                Animal.id != animal.id,
                Animal.status == AnimalStatus.ACTIVE.value,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if survivor is not None:
        return 0
    skipped = 0
    # Locked + re-checked like the kidding leftover skip: a concurrently
    # committed completion must survive.
    for check in (
        (await db.execute(select(Task).where(*litter_checks).order_by(Task.id).with_for_update()))
        .scalars()
        .all()
    ):
        if check.status != TaskStatus.PENDING.value:
            continue
        check.status = TaskStatus.SKIPPED.value
        check.skipped_by_id = None
        check.skipped_at = utcnow()
        check.skip_reason = "No kid of this litter is left in the herd"
        _clear_task_rejection(check)
        skipped += 1
    await db.flush()
    return skipped


async def replan_dam_after_last_kid_death(
    db: AsyncSession,
    farm: Farm,
    child: Animal,
    death_date: date,
) -> bool:
    """Replace a stale weaning plan when a kidding's final survivor dies.

    The animal status row and its KidEntry are two views of the same neonatal
    outcome. Keep them aligned, then schedule the same no-survivor recovery
    path used when a kidding starts with no live kids. Returns true only when
    the dam was actually replanned.
    """
    profile = GOAT_PROFILE
    # KidStatus.DIED records a *neonatal* mortality after a live birth, yet
    # every death routes through here (change_status calls it for any DEAD
    # transition) and KidEntry.animal_id is set once at birth and never
    # cleared. Realign the birth entry only while the child is still a
    # dependent young — one that has lived in its birth cohort since
    # delivery. A weaned juvenile or adult born on this farm keeps its ALIVE
    # birth outcome: that row is an immutable delivery fact, and flipping it
    # on a later death silently corrupts twin-rate / kids-per-kidding stats.
    # The bucket alone is not enough — a farm-born doe who later kids returns
    # to RECOVERY as a dam while her own birth entry still exists — so also
    # require that the child never left its birth cohort. A from_bucket row
    # by itself is not proof of that: history_override moves bypass
    # LEGAL_BUCKET_TRANSITIONS entirely (bucket_transition_error returns None
    # for that context), so an owner correcting a data-entry mistake can
    # round-trip the birth bucket without the kid ever weaning. So the test
    # is "left the birth cohort for any reason that is not a history
    # override". Kids are born into RECOVERY (with the dam) and only the
    # weaning duty (or a manual move) ever takes them out. A dam that kids in
    # her purchase quarantine (breeding-01) keeps her kids there until her
    # batch's release moves them to RECOVERY with her, which is no weaning;
    # a kid an owner later put in the quarantine pen is no such kid.
    if child.current_bucket not in DEPENDENT_KID_BUCKETS:
        return False
    in_dams_care = (
        await db.execute(
            select(Animal.id).where(Animal.id == child.id, _in_dams_care_clause()).limit(1)
        )
    ).scalar_one_or_none()
    if in_dams_care is None:
        return False
    entry = (
        await db.execute(
            select(KidEntry)
            .where(KidEntry.farm_id == farm.id, KidEntry.animal_id == child.id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if entry is None:
        return False
    kidding = (
        await db.execute(
            select(KiddingRecord)
            .where(
                KiddingRecord.id == entry.kidding_record_id,
                KiddingRecord.farm_id == farm.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if kidding is None:
        return False

    entry.status = KidStatus.DIED.value
    entry.mortality_reported_at = death_date

    # Every sibling-death transaction takes the shared kidding mutex, then
    # the dam, before asking whether a survivor remains. Two simultaneous
    # final deaths therefore cannot each observe the other kid as ACTIVE and
    # both leave the obsolete weaning plan behind.
    dam = (
        await db.execute(
            select(Animal)
            .where(Animal.id == kidding.doe_id, Animal.farm_id == farm.id)
            # A dam-retirement request already owns this row and later locks
            # her RECOVERY kids. This child-death request owns one such kid,
            # so waiting here would invert the lock order and deadlock. Fail
            # fast; the API maps PostgreSQL's lock-not-available to a retryable
            # 409 and rolls this death transaction back intact.
            .with_for_update(nowait=True)
        )
    ).scalar_one_or_none()

    surviving_id = (
        await db.execute(
            select(Animal.id)
            .join(KidEntry, KidEntry.animal_id == Animal.id)
            .where(
                KidEntry.farm_id == farm.id,
                KidEntry.kidding_record_id == kidding.id,
                Animal.farm_id == farm.id,
                Animal.id != child.id,
                Animal.status == AnimalStatus.ACTIVE.value,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if surviving_id is not None:
        return False

    now = utcnow()

    if dam is None or dam.status != AnimalStatus.ACTIVE.value:
        return False
    # Her litter's plan runs from RECOVERY, or from her purchase quarantine
    # while its release is pending (breeding-01): the release takes her to
    # RECOVERY, where the postpartum duty below moves her on. A dam the owner
    # isolated in the quarantine pen by override keeps the plan she has, as
    # before breeding-01: her weaning duty still completes from there.
    if dam.current_bucket != Bucket.RECOVERY.value and not await awaits_batch_release(db, dam):
        return False

    for task in await _pending_tasks_for(
        db,
        farm.id,
        for_update=True,
        animal_id=dam.id,
        category=TaskCategory.WEANING.value,
    ):
        # A doe can have retained historical duties from more than one
        # kidding. Close only this litter's duty: cancelling every duty for the
        # dam can erase a newer live litter's day-60 plan. New rows carry the
        # breeding link; the due-date fallback repairs pre-link legacy rows.
        if task.breeding_record_id not in (None, kidding.breeding_record_id):
            continue
        if task.breeding_record_id is None and task.due_date != kidding.date + timedelta(
            days=profile.weaning_days
        ):
            continue
        task.status = TaskStatus.SKIPPED.value
        task.skipped_by_id = None
        task.skipped_at = now
        task.skip_reason = "Final surviving kid died; weaning no longer applies"
        _clear_task_rejection(task)

    # Historical correction can put a doe through a second kidding while an
    # older litter still has a retained RECOVERY kid. If that older litter then
    # loses its final survivor, the newer dependent litter must keep the dam in
    # RECOVERY and retain its own weaning plan. A genuine prior RECOVERY exit
    # proves that an adult child merely returned to this bucket later and is no
    # longer dependent; history overrides deliberately do not prove weaning.
    other_dependent_id = (
        await db.execute(
            select(Animal.id)
            .where(
                Animal.farm_id == farm.id,
                Animal.dam_id == dam.id,
                Animal.id != child.id,
                Animal.status == AnimalStatus.ACTIVE.value,
                _in_dams_care_clause(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if other_dependent_id is not None:
        await db.flush()
        return False

    recorded_mortalities = [
        value
        for value in (
            (
                await db.execute(
                    select(KidEntry.mortality_reported_at).where(
                        KidEntry.farm_id == farm.id,
                        KidEntry.kidding_record_id == kidding.id,
                        KidEntry.mortality_reported_at.is_not(None),
                    )
                )
            ).scalars()
        )
        if value is not None
    ]
    recovery_anchor: date = max([kidding.date, death_date, *recorded_mortalities])
    due: date = recovery_anchor + timedelta(days=profile.postpartum_recovery_days)
    existing = (
        await db.execute(
            select(Task)
            .where(
                Task.farm_id == farm.id,
                Task.animal_id == dam.id,
                Task.breeding_record_id == kidding.breeding_record_id,
                Task.category == TaskCategory.BUCKET_MOVE.value,
                Task.status == TaskStatus.PENDING.value,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if existing is None:
        await _add_task(
            db,
            farm.id,
            f"Move {dam.tag_number} to RESTING after postpartum recovery",
            due,
            TaskCategory.BUCKET_MOVE,
            animal_id=dam.id,
            breeding_record_id=kidding.breeding_record_id,
            title_key="move_to_resting",
            title_args={"tag": dam.tag_number, "due_date": due.isoformat()},
        )
    else:
        existing.due_date = due
    # Register Q14 and the lactation row: her last kid is gone, so nothing
    # suckles her: a daily udder check while she dries off.
    await add_dry_off_udder_checks(
        db, farm.id, dam, kidding.breeding_record_id, recovery_anchor + timedelta(days=1)
    )
    await db.flush()
    return True
