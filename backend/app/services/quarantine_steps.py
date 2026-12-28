"""quarantine-v2: the one list rule of a purchase batch's protocol steps.

Protocol v2 (models/helpers QUARANTINE_STEPS) lists, on each step, the goats
the step is for on the record's dose day (I3: the batch review and the
writer read this one rule, so the reviewed set is the set the writer takes,
less the one deferral rule's left-out goats). ``batch_duty_list`` decides,
for each of the batch's ACTIVE goats in QUARANTINE:

* listed, perhaps with a mark (``marks``): a drench step keeps a goat with an
  earlier single or partial drench since its trigger and marks it (Q18); an
  ET + TT step keeps a goat with an ET dose since arrival and marks it (its
  tetanus is still owed); a booster step marks a goat whose course has a dose
  from another list (a herd round's FMD dose, Q18 (3));
* or left out (``not_listed``), with the reason:

  - BELOW_AGE: below the vaccine's valid first-dose age on the dose day (the
    template age less 7 days for a live vaccine, 14 otherwise; ET from 7 days
    for a bought kid, R12 (3)), reached by day 39 (owed in quarantine, R27);
  - NOT_APPLICABLE: reached only after day 39 (the kids' course gives it);
  - BELOW_DRENCH_AGE: under 2 months on a drench day (R7);
  - FULL_COMBINATION: a live farm drench since the trigger gave her every
    class the step gives, a class a caution left out for her counted as
    given; that record is her protocol drench (R8 (2));
  - ALREADY_DOSED: a single-programme vaccine step, with a farm dose of it
    since arrival (hfu-17), or a follow-up whose vaccine she has had since;
  - BOOSTER_NOT_DUE / COURSE_COMPLETE: a booster step (FMD_BOOSTER_DUE: an FMD
    dose since arrival 21+ days old and none 21+ days after the first;
    ET_BOOSTER_DUE: one ET dose group since arrival, 14+ days old).

A goat-list step lists only the goats its ``title_args.animal_ids`` name.
Farm doses only: a seller's dose (given_before_purchase) never counts toward
a protocol step (R9 (2)); a dose the farm gave on the purchase day counts for
a vaccine step, never for the drench (Q18 (2), R8 (4)). Per-goat age (R28): a
purchase stub dated from its batch's average age with no own age recorded and
no birth date counts as of unknown age: of valid vaccine and drench age.

The step builders (``add_conditional_step``, ``add_goat_list_step``) create a
step or merge goats into the PENDING untouched step of the same key, due date
and owner (a planner booking carries ``late_drench`` on a drench; the record
route's rows never do), under the batch row lock.

Round A, repair 1 gives each step decision one owner:

* ``closes_without_dose`` is the only definition of an empty set that closes
  a step (INV2): the review publishes it, the writer applies it, the health
  page reads it.
* ``settle_goat_list_steps`` is the goat-list steps' closure rule (INV1,
  INV6): a step none of whose named goats is left in quarantine is skipped
  (GOAT_LIST_EMPTY_SKIP_REASON); one whose every named goat still there got
  what it gives since is done (GIVEN_SINCE_NOTE, attributed to nobody);
  otherwise it names only the goats still owed. Scheduled steps are never
  system-closed.
* ``steps_listing`` answers per-goat readers (kidding, breeding) whether a
  batch step will dose a goat: the list rule and the deferral rule, both on
  the step's own dose day (INV8).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from sqlalchemy import String, and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import array as postgresql_array
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    MAX_BATCH_COUNT,
    QUARANTINE_STEP_BY_KEY,
    Animal,
    AnimalStatus,
    Bucket,
    Farm,
    HealthEvent,
    HealthEventProduct,
    HealthEventType,
    PurchaseBatch,
    QuarantineStep,
    QuarantineStepKind,
    QuarantineStepScope,
    Task,
    TaskCategory,
    TaskStatus,
    VaccineDeferral,
    VaccineFitnessMark,
    VaccineTemplate,
    live_health_event,
    quarantine_step_due,
    quarantine_step_spec,
)
from ..models.helpers import (
    BOUGHT_KID_ET_MIN_AGE_DAYS,
    QUARANTINE_DRENCH_MIN_AGE_MONTHS,
    QUARANTINE_LAST_AGE_DAY,
    fitted_tag_list,
)
from ..models.helpers import FMD_SPACING_EXEMPT_STEP_KEYS as FMD_SPACING_EXEMPT_STEP_KEYS
from ..models.medicine_reference import (
    ANTHELMINTIC_CLASSES,
    FLUKICIDE_ONLY_SUBSTANCES,
    MACROCYCLIC_LACTONES,
    classes_of,
)
from ..models.medicines import MedicineProductSubstance
from ..utils import add_months, business_date, utcnow
from ._common import _add_protocol_task, _add_task, _clear_task_rejection
from .health import (
    ET_TEMPLATE,
    PRE_KIDDING_ET_TEMPLATE,
    TETANUS_TEMPLATE,
    programmes_given_by_task,
    template_names_for_task,
    title_gives_tetanus,
)
from .vaccine_course import BOOSTER_COUNT_MIN_DAYS, merge_near_duplicates, valid_dose_from

NotListedReason = Literal[
    "BELOW_AGE",
    "NOT_APPLICABLE",
    "BELOW_DRENCH_AGE",
    "FULL_COMBINATION",
    "ALREADY_DOSED",
    "BOOSTER_NOT_DUE",
    "COURSE_COMPLETE",
]
NOT_LISTED_REASONS: tuple[NotListedReason, ...] = (
    "BELOW_AGE",
    "NOT_APPLICABLE",
    "BELOW_DRENCH_AGE",
    "FULL_COMBINATION",
    "ALREADY_DOSED",
    "BOOSTER_NOT_DUE",
    "COURSE_COMPLETE",
)
# R21, R22: the FMD (and HS) booster comes 21 or more days after dose 1.
COURSE_BOOSTER_MIN_DAYS = 21
# R12: the ET booster comes 14 or more days after dose 1 (vaccine_course).
ET_BOOSTER_MIN_DAYS = BOOSTER_COUNT_MIN_DAYS
# The goat-list step settle_goat_list_steps skips because nobody it names is
# left in quarantine. The release accepts it: services/tasks
# _guard_quarantine_release takes any SKIPPED step that is not a scheduled one.
GOAT_LIST_EMPTY_SKIP_REASON = "No listed goat is left in quarantine"
# R24 (2), INV6: a goat-list step every goat of which (still in quarantine)
# had what it gives since closes as done, with no dose recorded through it and
# attributed to nobody; the note and closure ride in title_args (a DONE row
# cannot carry skip_reason: the feed-reorder-fu-01 convention).
GIVEN_SINCE_NOTE = "Given since: every goat it listed has had this dose"
GIVEN_SINCE_CLOSURE = "given_since"
# The name the note had before repair 1.
FOLLOW_UP_GIVEN_SINCE_NOTE = GIVEN_SINCE_NOTE
FOLLOW_UP_KEYS: frozenset[str] = frozenset({"quarantine_tt_follow_up", "quarantine_et_follow_up"})
# The not-listed reasons that mean a goat got what the step gives (settle's
# 'given since').
SETTLED_REASONS: frozenset[str] = frozenset(
    {"ALREADY_DOSED", "FULL_COMBINATION", "COURSE_COMPLETE"}
)
# The planner's dose-1 ET catch-up: a goat given an ET-giving dose since
# arrival is no longer owed her dose 1 there (repair 1, S15).
_CATCH_UP_ET_KEY = "quarantine_catch_up_et"
# The drench steps that give the quarantine's four drug groups (R7, R18).
_FOUR_GROUP_DRENCH_KEYS: frozenset[str] = frozenset(
    {"quarantine_deworm", "quarantine_drench_catch_up", "quarantine_redrench"}
)
_FLUKE_DRENCH_KEY = "quarantine_fluke_drench"
_FLUKE_SUBSTANCE = "triclabendazole"
_FMD = "FMD"
_HS = "Haemorrhagic Septicaemia (HS)"
_ET_GIVING: frozenset[str] = frozenset({ET_TEMPLATE, PRE_KIDDING_ET_TEMPLATE})


def quarantine_programme_enabled(farm: Farm, programme: str) -> bool:
    """Whether the farm's programme ``programme`` is on, for a new batch's
    protocol (Q7: HS on days 18 and 39 where HS is enabled).

    A documented stub: the per-farm programme switch is herd-vaccines-02's,
    and until it lands HS (and CCPP) are off on every farm (register Q5,
    health-07: CONDITIONAL programmes, off by default), so no batch's protocol
    gives HS. A batch bought before the switch keeps the protocol it was
    bought with (``PurchaseBatch.hs_in_protocol``)."""
    del farm, programme
    return False


def step_of(task: Task) -> QuarantineStep | None:
    """The protocol step a batch-linked duty is (its title key), or None."""
    if task.purchase_batch_id is None or task.title_key is None:
        return None
    return QUARANTINE_STEP_BY_KEY.get(task.title_key)


def listed_animal_ids(task: Task) -> frozenset[int] | None:
    """A goat-list step's ``title_args.animal_ids`` (None for any other duty)."""
    step = step_of(task)
    if step is None or step.scope != QuarantineStepScope.GOATS:
        return None
    raw = (task.title_args or {}).get("animal_ids")
    if not isinstance(raw, list):
        return frozenset()
    return frozenset(
        item for item in raw if isinstance(item, int) and not isinstance(item, bool) and item > 0
    )


def quarantine_dob(animal: Animal) -> date | None:
    """R28: her birth date for the per-goat quarantine rules, or None when her
    age is unknown (a purchase stub dated from its batch's average age with no
    own age recorded and no birth date)."""
    if animal.date_of_birth is not None:
        return animal.date_of_birth
    if animal.purchase_batch_id is not None and animal.own_age_recorded_on is None:
        return None
    return animal.estimated_dob


def vaccine_valid_from(
    programme: str, first_dose_age_months: float | None, dob: date | None
) -> date | None:
    """The first day a dose of ``programme`` counts for a bought goat born on
    ``dob`` (None: any day, an unknown age counting as of valid age, R28): the
    template age less the valid-dose tolerance (vaccine_course), and for ET 7
    days old (R12 (3): her dam's ET status is unknown)."""
    if dob is None:
        return None
    if programme in _ET_GIVING:
        return dob + timedelta(days=BOUGHT_KID_ET_MIN_AGE_DAYS)
    return valid_dose_from(programme, first_dose_age_months, dob)


def drench_age_from(dob: date | None) -> date | None:
    """The day a bought goat reaches the quarantine drench's age (R7)."""
    return add_months(dob, QUARANTINE_DRENCH_MIN_AGE_MONTHS) if dob is not None else None


@dataclass(frozen=True)
class ListMark:
    """A listed goat's earlier dose the crew is told of."""

    animal_id: int
    animal_tag: str
    component: str
    date: date
    product_name: str | None = None


@dataclass(frozen=True)
class LeftOut:
    """Why a goat of the batch is not on this step's list: ``date`` is the
    dose or record that answered it (ALREADY_DOSED, FULL_COMBINATION,
    COURSE_COMPLETE), or the day she reaches the age or booster
    (BELOW_AGE, BELOW_DRENCH_AGE, BOOSTER_NOT_DUE; None: no dose 1 yet)."""

    animal_id: int
    animal_tag: str
    reason: NotListedReason
    component: str | None
    date: date | None


@dataclass(frozen=True)
class DutyList:
    """The step's list on a dose day: who it lists (id order), the marks, and
    every goat of its scope it leaves out, by id."""

    step: QuarantineStep | None
    listed: tuple[Animal, ...]
    marks: tuple[ListMark, ...]
    not_listed: Mapping[int, LeftOut]

    @property
    def listed_ids(self) -> list[int]:
        return [animal.id for animal in self.listed]


@dataclass(frozen=True)
class _VaccineDose:
    day: date
    programmes: frozenset[str]
    purchase_batch_id: int | None
    product_name: str | None


@dataclass(frozen=True)
class _DrenchDose:
    day: date
    event_id: int
    given: frozenset[str]
    omitted: frozenset[str]
    product_name: str | None
    purchase_batch_id: int | None


async def _farm_vaccine_doses(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], *, since: date, upto: date
) -> dict[int, list[_VaccineDose]]:
    """These goats' live farm VACCINE doses (never a seller's) with a dose day
    from ``since`` through ``upto``, oldest first, with the programmes each
    gave (the evidence rule, services/health_rounds.vaccine_dose_lines)."""
    from .health_rounds import vaccine_dose_lines

    found: dict[int, list[_VaccineDose]] = {}
    if not animal_ids or since > upto:
        return found
    for line in await vaccine_dose_lines(db, farm_id, animal_ids, upto=upto, since=since):
        if line.seller or not line.programmes:
            continue
        found.setdefault(line.animal_id, []).append(
            _VaccineDose(line.dose_day, line.programmes, line.purchase_batch_id, None)
        )
    return found


async def farm_drench_doses(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], *, since: date, upto: date
) -> dict[int, list[_DrenchDose]]:
    """These goats' live farm drench records (every DEWORMING record, and a
    record giving a macrocyclic lactone: health_rounds.drench_record_clause;
    never a seller's) dated from ``since`` through ``upto``, oldest first:
    the substances each gave her, and those of the registered products left
    out for her on it (omitted_products)."""
    found: dict[int, list[_DrenchDose]] = {}
    ids = sorted(set(animal_ids))
    if not ids or since > upto:
        return found
    dose_day = func.coalesce(HealthEvent.dosed_on, HealthEvent.date)
    rows = (
        await db.execute(
            select(
                HealthEvent.id,
                HealthEvent.animal_id,
                dose_day,
                HealthEvent.substances,
                HealthEvent.product_name,
                HealthEvent.purchase_batch_id,
            )
            .where(
                HealthEvent.farm_id == farm_id,
                HealthEvent.animal_id.in_(ids),
                HealthEvent.given_before_purchase.is_(False),
                dose_day >= since,
                dose_day <= upto,
                live_health_event(),
                or_(
                    HealthEvent.type == HealthEventType.DEWORMING.value,
                    HealthEvent.substances.has_any(
                        postgresql_array(list(MACROCYCLIC_LACTONES), type_=String)
                    ),
                ),
            )
            .order_by(HealthEvent.animal_id, dose_day, HealthEvent.id)
        )
    ).all()
    if not rows:
        return found
    event_ids = [int(row[0]) for row in rows]
    omitted: dict[int, set[str]] = {}
    for event_id, substance in (
        await db.execute(
            select(HealthEventProduct.health_event_id, MedicineProductSubstance.substance)
            .join(
                MedicineProductSubstance,
                and_(
                    MedicineProductSubstance.product_id == HealthEventProduct.product_id,
                    MedicineProductSubstance.farm_id == HealthEventProduct.farm_id,
                ),
            )
            .where(
                HealthEventProduct.farm_id == farm_id,
                HealthEventProduct.health_event_id.in_(event_ids),
                HealthEventProduct.given.is_(False),
            )
        )
    ).all():
        omitted.setdefault(int(event_id), set()).add(str(substance))
    for event_id, animal_id, day, substances, product_name, batch_id in rows:
        if animal_id is None:
            continue
        found.setdefault(int(animal_id), []).append(
            _DrenchDose(
                day,
                int(event_id),
                frozenset(substances or ()),
                frozenset(omitted.get(int(event_id), ())),
                product_name,
                int(batch_id) if batch_id is not None else None,
            )
        )
    return found


def drench_classes(substances: frozenset[str], *, oxyclozanide: bool = False) -> frozenset[str]:
    """The quarantine drench's drug groups these substances give: a
    flukicide-only substance (triclabendazole, oxyclozanide) gives no
    roundworm group, except oxyclozanide in place of closantel on a re-drench
    that names it (R18 (2): amphistome eggs)."""
    kept = {
        code
        for code in substances
        if code not in FLUKICIDE_ONLY_SUBSTANCES or (oxyclozanide and code == "oxyclozanide")
    }
    return frozenset(classes_of(kept)) & frozenset(ANTHELMINTIC_CLASSES)


def full_combination(key: str, dose: _DrenchDose, *, oxyclozanide: bool = False) -> bool:
    """R8 (2): ``dose`` gave her every class the drench step ``key`` gives (the
    four groups; triclabendazole for the fluke drench), a class a medicine
    caution left out for her (an omitted product) counted as given."""
    if key == _FLUKE_DRENCH_KEY:
        return _FLUKE_SUBSTANCE in dose.given or _FLUKE_SUBSTANCE in dose.omitted
    if key not in _FOUR_GROUP_DRENCH_KEYS:
        return False
    given = drench_classes(dose.given | dose.omitted, oxyclozanide=oxyclozanide)
    return given >= frozenset(ANTHELMINTIC_CLASSES)


def gives_full_combination(task: Task, dose: _DrenchDose) -> bool:
    """full_combination for a drench step (its key and oxyclozanide arg)."""
    return full_combination(
        task.title_key or "",
        dose,
        oxyclozanide=bool((task.title_args or {}).get("oxyclozanide")),
    )


def drench_trigger(task: Task, batch: PurchaseBatch, timezone_name: str) -> date:
    """The day a drench step's full-combination test counts from (R8 (2)):
    the day after the purchase for the day-4 drench and a drench catch-up (a
    dose dated on the purchase day never exempts, R8 (4)); the day the
    step was created (its result came in) for a re-drench or fluke drench."""
    if task.title_key in ("quarantine_redrench", _FLUKE_DRENCH_KEY):
        return business_date(task.created_at, timezone_name)
    return batch.date + timedelta(days=1)


def _course_programme(step: QuarantineStep | None, programmes: Sequence[str]) -> str | None:
    if step is not None and step.booster_of is not None:
        return step.booster_of
    return programmes[0] if programmes else None


async def _first_dose_ages(db: AsyncSession) -> dict[str, float | None]:
    return {
        str(name): (float(age) if age is not None else None)
        for name, age in (
            await db.execute(select(VaccineTemplate.name, VaccineTemplate.first_dose_age_months))
        ).all()
    }


def _gives(dose: _VaccineDose, programme: str) -> bool:
    if programme == ET_TEMPLATE:
        return bool(dose.programmes & _ET_GIVING)
    return programme in dose.programmes


async def batch_duty_list(
    db: AsyncSession,
    task: Task,
    quarantine: Sequence[Animal],
    dose_day: date,
) -> DutyList:
    """The step's list on ``dose_day`` from ``quarantine`` (the batch's ACTIVE
    goats in QUARANTINE, in id order: the writer passes its locked rows). See
    the module docstring for the reasons. A duty that is no v2 step keeps
    hfu-17's rule (a single-programme vaccine duty leaves out a goat dosed
    with its vaccine since arrival)."""
    step = step_of(task)
    batch = await db.get(PurchaseBatch, task.purchase_batch_id) if task.purchase_batch_id else None
    farm = await db.get(Farm, task.farm_id)
    timezone_name = farm.timezone if farm is not None else "Asia/Kolkata"
    candidates = list(quarantine)
    named = listed_animal_ids(task)
    if named is not None:
        candidates = [animal for animal in candidates if animal.id in named]
    if batch is None or not candidates:
        return DutyList(step, tuple(candidates), (), {})
    programmes = list(template_names_for_task(task.title, task.category))
    not_listed: dict[int, LeftOut] = {}
    marks: list[ListMark] = []
    ids = [animal.id for animal in candidates]
    if task.category == TaskCategory.DEWORMING.value:
        trigger = drench_trigger(task, batch, timezone_name)
        drenches = await farm_drench_doses(db, task.farm_id, ids, since=trigger, upto=dose_day)
        for animal in candidates:
            reached = drench_age_from(quarantine_dob(animal))
            if reached is not None and dose_day < reached:
                not_listed[animal.id] = LeftOut(
                    animal.id, animal.tag_number, "BELOW_DRENCH_AGE", "Deworming", reached
                )
                continue
            own = drenches.get(animal.id, [])
            full = next(
                (dose for dose in reversed(own) if gives_full_combination(task, dose)), None
            )
            if full is not None:
                not_listed[animal.id] = LeftOut(
                    animal.id, animal.tag_number, "FULL_COMBINATION", "Deworming", full.day
                )
                continue
            if own:
                latest = own[-1]
                marks.append(
                    ListMark(
                        animal.id, animal.tag_number, "Deworming", latest.day, latest.product_name
                    )
                )
        listed = tuple(animal for animal in candidates if animal.id not in not_listed)
        return DutyList(step, listed, tuple(marks), not_listed)
    if task.category != TaskCategory.VACCINE.value or not programmes:
        return DutyList(step, tuple(candidates), (), {})
    course = _course_programme(step, programmes)
    doses = await _farm_vaccine_doses(db, task.farm_id, ids, since=batch.date, upto=dose_day)
    ages = await _first_dose_ages(db)
    last_age_day = quarantine_step_due(batch, QUARANTINE_LAST_AGE_DAY)
    key = task.title_key or ""
    follow_up = key in FOLLOW_UP_KEYS
    combined = title_gives_tetanus(task.title) and not follow_up
    for animal in candidates:
        given_doses = doses.get(animal.id, [])
        tag = animal.tag_number
        if step is not None and step.booster_of is not None and course is not None:
            left = _booster_list(animal, given_doses, course, dose_day, batch)
            if isinstance(left, LeftOut):
                not_listed[animal.id] = left
            elif left is not None:
                marks.append(left)
            continue
        if follow_up:
            since = _iso((task.title_args or {}).get("since")) or batch.date
            missing = TETANUS_TEMPLATE if key == "quarantine_tt_follow_up" else ET_TEMPLATE
            given = [
                dose
                for dose in given_doses
                if dose.day >= since and _gives_component(dose, missing)
            ]
            if given:
                not_listed[animal.id] = LeftOut(
                    animal.id, tag, "ALREADY_DOSED", missing, given[-1].day
                )
            continue
        primary = programmes[0]
        valid = vaccine_valid_from(primary, ages.get(primary), quarantine_dob(animal))
        if valid is not None and dose_day < valid:
            reason: NotListedReason = "BELOW_AGE" if valid <= last_age_day else "NOT_APPLICABLE"
            not_listed[animal.id] = LeftOut(animal.id, tag, reason, primary, valid)
            continue
        earlier = [dose for dose in given_doses if _gives(dose, primary)]
        if not earlier:
            continue
        if key == _CATCH_UP_ET_KEY:
            # Repair 1 (S15): the planner's dose-1 ET catch-up; her ET-giving
            # farm dose since arrival was her dose 1 (the scheduled ET + TT
            # steps keep and mark her: their tetanus is still owed, Q18).
            not_listed[animal.id] = LeftOut(
                animal.id, tag, "ALREADY_DOSED", primary, earlier[-1].day
            )
            continue
        if (step is not None and (step.keeps_listed or combined)) or (step is None and combined):
            latest_dose = earlier[-1]
            # health-fu-03: a pregnant arrival's pre-kidding ET + TT is named
            # as such ('had pre-kidding ET + TT'), not as a herd ET dose.
            component = (
                PRE_KIDDING_ET_TEMPLATE
                if primary == ET_TEMPLATE and PRE_KIDDING_ET_TEMPLATE in latest_dose.programmes
                else primary
            )
            marks.append(ListMark(animal.id, tag, component, latest_dose.day))
            continue
        not_listed[animal.id] = LeftOut(animal.id, tag, "ALREADY_DOSED", primary, earlier[-1].day)
    listed = tuple(animal for animal in candidates if animal.id not in not_listed)
    return DutyList(step, listed, tuple(marks), not_listed)


def _gives_component(dose: _VaccineDose, component: str) -> bool:
    if component == TETANUS_TEMPLATE:
        return TETANUS_TEMPLATE in dose.programmes or PRE_KIDDING_ET_TEMPLATE in dose.programmes
    return bool(dose.programmes & _ET_GIVING)


def _booster_list(
    animal: Animal,
    own: Sequence[_VaccineDose],
    course: str,
    dose_day: date,
    batch: PurchaseBatch,
) -> LeftOut | ListMark | None:
    """A booster step's decision for one goat: None (listed), a ListMark
    (listed and marked: a dose of her course from another list), or why she is
    left out."""
    tag = animal.tag_number
    given = sorted((dose for dose in own if _gives(dose, course)), key=lambda dose: dose.day)
    if not given:
        return LeftOut(animal.id, tag, "BOOSTER_NOT_DUE", course, None)
    other_list = any(dose.purchase_batch_id != batch.id for dose in given)
    if course == ET_TEMPLATE:
        groups = merge_near_duplicates(given, lambda dose: dose.day)
        if len(groups) >= 2:
            return LeftOut(animal.id, tag, "COURSE_COMPLETE", course, groups[1][0].day)
        first = groups[0][0].day
        due = first + timedelta(days=ET_BOOSTER_MIN_DAYS)
    else:
        first = given[0].day
        due = first + timedelta(days=COURSE_BOOSTER_MIN_DAYS)
        boosted = next((dose for dose in given if dose.day >= due), None)
        if boosted is not None:
            return LeftOut(animal.id, tag, "COURSE_COMPLETE", course, boosted.day)
    if dose_day < due:
        return LeftOut(animal.id, tag, "BOOSTER_NOT_DUE", course, due)
    if other_list:
        return ListMark(animal.id, tag, course, given[-1].day)
    return None


def _iso(value: object) -> date | None:
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


async def quarantine_goats(
    db: AsyncSession, farm_id: int, purchase_batch_id: int, *, lock: bool = False
) -> list[Animal]:
    """The batch's ACTIVE goats in QUARANTINE, in id order (locked FOR UPDATE
    when ``lock``)."""
    statement = (
        select(Animal)
        .where(
            Animal.farm_id == farm_id,
            Animal.purchase_batch_id == purchase_batch_id,
            Animal.status == AnimalStatus.ACTIVE.value,
            Animal.current_bucket == Bucket.QUARANTINE.value,
        )
        .order_by(Animal.id)
        .limit(MAX_BATCH_COUNT)
    )
    if lock:
        statement = statement.with_for_update()
    return list((await db.execute(statement)).scalars())


async def step_untouched(db: AsyncSession, task: Task) -> bool:
    """A PENDING step with nothing recorded against it: no completion facts,
    no fitness mark on it and no deferral row of it (a goat-list step the
    planner may re-date or merge into)."""
    if (
        task.status != TaskStatus.PENDING.value
        or task.completed_by_id is not None
        or task.completed_at is not None
        or task.skipped_at is not None
        or task.rejected_at is not None
    ):
        return False
    marked = (
        await db.execute(
            select(
                exists().where(
                    VaccineFitnessMark.farm_id == task.farm_id,
                    VaccineFitnessMark.task_id == task.id,
                )
            )
        )
    ).scalar_one()
    if marked:
        return False
    deferred = (
        await db.execute(
            select(
                exists().where(
                    VaccineDeferral.farm_id == task.farm_id, VaccineDeferral.task_id == task.id
                )
            )
        )
    ).scalar_one()
    return not deferred


async def _lock_batch(db: AsyncSession, batch: PurchaseBatch) -> None:
    await db.execute(
        select(PurchaseBatch.id)
        .where(PurchaseBatch.id == batch.id, PurchaseBatch.farm_id == batch.farm_id)
        .with_for_update()
    )


async def pending_steps(
    db: AsyncSession, batch: PurchaseBatch, key: str, *, due: date | None = None
) -> list[Task]:
    """The batch's PENDING steps of ``key`` (due ``due`` when given), oldest first."""
    conditions = [
        Task.farm_id == batch.farm_id,
        Task.purchase_batch_id == batch.id,
        Task.title_key == key,
        Task.status == TaskStatus.PENDING.value,
    ]
    if due is not None:
        conditions.append(Task.due_date == due)
    return list(
        (
            await db.execute(select(Task).where(*conditions).order_by(Task.id).with_for_update())
        ).scalars()
    )


def _set_goats(task: Task, batch: PurchaseBatch, animals: Sequence[tuple[int, str]]) -> None:
    """Write a goat-list step's goats (title_args and its English title)."""
    ordered = sorted(set(animals))
    spec = quarantine_step_spec(
        batch,
        task.title_key or "",
        task.due_date,
        animals=ordered,
        extra={
            name: value
            for name, value in (task.title_args or {}).items()
            if name not in ("batch_id", "day", "due_date", "animal_ids", "tags")
        },
    )
    task.title_args = spec["title_args"]
    task.title = spec["title"]


async def add_conditional_step(
    db: AsyncSession, batch: PurchaseBatch, key: str, due: date, **args: object
) -> Task:
    """A CONDITIONAL step (a fluke drench, a re-drench) of ``batch`` due on
    ``due``: the PENDING one of that key and due date if there is one, else a
    new protocol step. Under the batch row lock."""
    await _lock_batch(db, batch)
    await db.flush()
    existing = await pending_steps(db, batch, key, due=due)
    if existing:
        return existing[0]
    spec = quarantine_step_spec(batch, key, due, extra=args)
    task = await _add_protocol_task(db, batch, spec)
    await db.flush()
    return task


async def add_goat_list_step(
    db: AsyncSession,
    batch: PurchaseBatch,
    key: str,
    due: date,
    animals: Sequence[tuple[int, str]],
    **args: object,
) -> Task | None:
    """A GOAT_LIST step of ``batch`` due on ``due`` naming ``animals`` ((id,
    tag) pairs): merged into the PENDING untouched step of that key, due date
    and owner when there is one (one step per programme, day and owner, the
    merged list), else a new protocol step. Under the batch row lock. None
    when ``animals`` is empty. ``late_drench`` marks a planner-owned drench
    booking; a merge never crosses owners (INV7)."""
    if not animals:
        return None
    await _lock_batch(db, batch)
    await db.flush()
    planner_owned = bool(args.get("late_drench"))
    for task in await pending_steps(db, batch, key, due=due):
        if not await step_untouched(db, task):
            continue
        if bool((task.title_args or {}).get("late_drench")) != planner_owned:
            # INV7: one owner per row: a planner-owned drench booking
            # (late_drench) and the record route's not-drinking drench never
            # share a row, so the planner's re-plan never drops her.
            continue
        have = listed_animal_ids(task) or frozenset()
        tags = dict(
            zip(
                [
                    item
                    for item in (task.title_args or {}).get("animal_ids", [])
                    if isinstance(item, int)
                ],
                [str(item) for item in (task.title_args or {}).get("tags", [])],
                strict=False,
            )
        )
        merged = {animal_id: tags.get(animal_id, "") for animal_id in have}
        merged.update(dict(animals))
        if set(merged) != set(have):
            _set_goats(task, batch, list(merged.items()))
        return task
    spec = quarantine_step_spec(batch, key, due, animals=animals, extra=args)
    task = await _add_protocol_task(db, batch, spec)
    await db.flush()
    return task


async def set_step_goats(
    db: AsyncSession, task: Task, batch: PurchaseBatch, animals: Sequence[tuple[int, str]]
) -> None:
    """Replace an untouched goat-list step's goats (the planner's re-plan)."""
    _set_goats(task, batch, animals)
    await db.flush()


def _goat_list_keys() -> list[str]:
    return sorted(
        key
        for key, step in QUARANTINE_STEP_BY_KEY.items()
        if step.kind == QuarantineStepKind.GOAT_LIST
    )


def _named_tags(task: Task) -> dict[int, str]:
    """A goat-list step's {animal id: tag} from its title_args."""
    args = task.title_args or {}
    ids = [item for item in args.get("animal_ids", []) if isinstance(item, int)]
    tags = [str(item) for item in args.get("tags", [])]
    return dict(zip(ids, tags, strict=False))


async def settle_goat_list_steps(
    db: AsyncSession, batch: PurchaseBatch, *, business_day: date
) -> list[int]:
    """The goat-list steps' one closure rule (repair 1: INV1, INV6). Locks the
    batch row (every caller already holds it: Animal -> Batch -> Task), then
    the batch's PENDING GOAT_LIST steps FOR UPDATE in ascending id. For each:

    (i) none of the goats it names is ACTIVE in QUARANTINE: system SKIPPED,
        GOAT_LIST_EMPTY_SKIP_REASON (the release accepts it);
    (ii) otherwise its list on max(business day, due) lists nobody and every
         goat it names still there is left out as given since (ALREADY_DOSED,
         FULL_COMBINATION, COURSE_COMPLETE): system DONE, completed by nobody,
         with GIVEN_SINCE_NOTE and closure 'given_since' in title_args,
         naming only the goats still there;
    (iii) otherwise it names only the goats still there whose dose is still
          owed (title_args and its English title), so a tablet title never
          asks a second dose.

    Scheduled steps are never touched. Returns the ids of the steps it
    closed or trimmed."""
    await _lock_batch(db, batch)
    await db.flush()
    steps = list(
        (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == batch.farm_id,
                    Task.purchase_batch_id == batch.id,
                    Task.status == TaskStatus.PENDING.value,
                    Task.title_key.in_(_goat_list_keys()),
                )
                .order_by(Task.id)
                .with_for_update()
            )
        ).scalars()
    )
    if not steps:
        return []
    goats = await quarantine_goats(db, batch.farm_id, batch.id)
    present = {animal.id for animal in goats}
    changed: list[int] = []
    for task in steps:
        named = _named_tags(task)
        here = {animal_id: tag for animal_id, tag in named.items() if animal_id in present}
        if not here:
            task.status = TaskStatus.SKIPPED.value
            task.skipped_by_id = None
            task.skipped_at = utcnow()
            task.skip_reason = GOAT_LIST_EMPTY_SKIP_REASON
            changed.append(task.id)
            continue
        duty = await batch_duty_list(db, task, goats, max(business_day, task.due_date))
        settled = {
            animal_id
            for animal_id, left in duty.not_listed.items()
            if left.reason in SETTLED_REASONS
        }
        if not duty.listed and set(here) <= settled:
            if set(here) != set(named):
                _set_goats(task, batch, sorted(here.items()))
            task.status = TaskStatus.DONE.value
            task.completed_at = utcnow()
            task.completed_by_id = None
            _clear_task_rejection(task)
            task.title_args = {
                **(task.title_args or {}),
                "system_note": GIVEN_SINCE_NOTE,
                "closure": GIVEN_SINCE_CLOSURE,
            }
            changed.append(task.id)
            continue
        owed = {animal_id: tag for animal_id, tag in here.items() if animal_id not in settled}
        if set(owed) != set(named):
            _set_goats(task, batch, sorted(owed.items()))
            changed.append(task.id)
    if changed:
        await db.flush()
    return changed


def closes_without_dose(
    duty_list: DutyList,
    deferred_ids: Collection[int],
    drench_later_ids: Collection[int] = (),
) -> bool:
    """INV2: the only definition of an empty set that closes a step. True when
    the step's list (``duty_list``) less the goats the one deferral rule
    defers and the goats ticked 'not drinking: drench later' is empty, and
    at least one goat of the step's scope was left out by the list rule, the
    deferral rule or a not-drinking tick (a step with nobody of its scope in
    quarantine is never closed this way: settle_goat_list_steps closes it)."""
    remaining = set(duty_list.listed_ids) - set(deferred_ids) - set(drench_later_ids)
    if remaining:
        return False
    return bool(duty_list.not_listed) or bool(deferred_ids) or bool(drench_later_ids)


async def steps_listing(
    db: AsyncSession,
    animal: Animal,
    *,
    today: date,
    programme: str,
    combined_only: bool = False,
) -> list[Task]:
    """The PENDING VACCINE protocol steps of her batch that will dose her with
    ``programme`` (INV8, I3), in due order: each step that gives it
    (programmes_given_by_task) is kept only when, on its own dose day
    max(``today``, due), its list (batch_duty_list) lists her and the one
    deferral rule (a batch list, its guards and fitness included) defers no
    programme of it for her. ``combined_only``: only a combined ET + TT step
    (not a follow-up), the one that gives her tetanus with her ET. Empty
    unless she is ACTIVE in QUARANTINE with a purchase batch."""
    from .health_rounds import load_deferral_facts
    from .vaccine_deferrals import ListKind, all_deferrals

    if (
        animal.purchase_batch_id is None
        or animal.status != AnimalStatus.ACTIVE.value
        or animal.current_bucket != Bucket.QUARANTINE.value
    ):
        return []
    candidates = list(
        (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == animal.farm_id,
                    Task.purchase_batch_id == animal.purchase_batch_id,
                    Task.animal_id.is_(None),
                    Task.status == TaskStatus.PENDING.value,
                    Task.category == TaskCategory.VACCINE.value,
                )
                .order_by(Task.due_date, Task.id)
            )
        ).scalars()
    )
    giving: list[tuple[Task, tuple[str, ...]]] = []
    for task in candidates:
        if step_of(task) is None:
            continue
        given = tuple(programmes_given_by_task(task.title, task.category))
        if programme not in given:
            continue
        if combined_only and (
            not title_gives_tetanus(task.title) or (task.title_key or "") in FOLLOW_UP_KEYS
        ):
            continue
        giving.append((task, given))
    if not giving:
        return []
    goats = await quarantine_goats(db, animal.farm_id, animal.purchase_batch_id)
    kept: list[Task] = []
    for task, given in giving:
        dose_day = max(today, task.due_date)
        duty = await batch_duty_list(db, task, goats, dose_day)
        if animal.id not in duty.listed_ids:
            continue
        facts = (
            await load_deferral_facts(
                db,
                animal.farm_id,
                [animal.id],
                [dose_day],
                list(given),
                today=today,
                kind=ListKind.BATCH,
                list_task=task,
            )
        ).get(animal.id)
        if facts is not None and any(
            all_deferrals(facts, name, dose_day, ListKind.BATCH) for name in given
        ):
            continue
        kept.append(task)
    return kept


def goat_list_title(batch: PurchaseBatch, key: str, tags: Sequence[str]) -> str:
    """The English title of a goat-list step naming ``tags`` (tests and the
    batch read: '+N more' fitting)."""
    step = QUARANTINE_STEP_BY_KEY[key]
    return fitted_tag_list(f"[Batch #{batch.id}] {step.title}", list(tags))


# R10: the vet's look at a goat in quarantine not drinking on two drench days
# running (a HEALTH_CHECK on the goat for the VET role, never a batch link).
NOT_DRINKING_VET_KEY = "quarantine_not_drinking_vet"
NOT_DRINKING_VET_TITLE = (
    "Vet: {tag} in quarantine has not drunk on two drench days — a hospital-pen case: see "
    "her today; she is drenched once she drinks"
)


async def add_not_drinking_vet(
    db: AsyncSession, batch: PurchaseBatch, animal_id: int, tag: str, day: date
) -> None:
    """One PENDING not-drinking vet duty per goat (R10)."""
    pending = (
        await db.execute(
            select(Task.id)
            .where(
                Task.farm_id == batch.farm_id,
                Task.animal_id == animal_id,
                Task.title_key == NOT_DRINKING_VET_KEY,
                Task.status == TaskStatus.PENDING.value,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if pending is not None:
        return
    short = tag[:50]
    await _add_task(
        db,
        batch.farm_id,
        NOT_DRINKING_VET_TITLE.format(tag=short),
        day,
        TaskCategory.HEALTH_CHECK,
        animal_id=animal_id,
        title_key=NOT_DRINKING_VET_KEY,
        title_args={"tag": short, "batch_id": batch.id, "due_date": day.isoformat()},
    )
    await db.flush()
