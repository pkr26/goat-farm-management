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
    given; that record is her protocol drench (R8 (2)); for a re-drench, also
    one on the failing sample's own day when she had her protocol drench
    before it (repair 4: that is her re-drench, services/quarantine_counts);
  - FIRST_DRENCH_RECENT (a re-drench, repair 5): her first four drugs are
    under 14 days old (her own count, 14 days after them, decides), or her
    last closantel or oxyclozanide under 21 (she gets her own four-drug
    catch-up on that day; Q18, IR43);
  - BAKRID_HOLD (the fluke drench given only to be safe, no eggs found): a
    male of a Bakrid's lot that triclabendazole's withdrawal would take out
    of it; with eggs found he is listed, and warned (CAL-BAKRID);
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
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Literal

from sqlalchemy import String, and_, exists, func, literal, or_, select
from sqlalchemy.dialects.postgresql import array as postgresql_array
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    MAX_BATCH_COUNT,
    QUARANTINE_STEP_BY_KEY,
    Animal,
    AnimalStatus,
    AnimalTestSample,
    Bucket,
    Farm,
    HealthEvent,
    HealthEventProduct,
    HealthEventType,
    PurchaseBatch,
    QuarantineStep,
    QuarantineStepClose,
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
    POST_DRENCH_COUNT_DAYS,
    QUARANTINE_DRENCH_MIN_AGE_MONTHS,
    QUARANTINE_LAST_AGE_DAY,
)
from ..models.helpers import FMD_SPACING_EXEMPT_STEP_KEYS as FMD_SPACING_EXEMPT_STEP_KEYS
from ..models.medicine_reference import (
    ANTHELMINTIC_CLASSES,
    FLUKICIDE_ONLY_SUBSTANCES,
    MACROCYCLIC_LACTONES,
    MEDICINE_MEAT_WITHDRAWAL_DAYS,
    SALICYLANILIDE_REPEAT_MIN_DAYS,
    SALICYLANILIDES,
    classes_of,
)
from ..models.medicines import MedicineProductSubstance
from ..utils import add_months, utcnow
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
    "FIRST_DRENCH_RECENT",
    "BAKRID_HOLD",
]
NOT_LISTED_REASONS: tuple[NotListedReason, ...] = (
    "BELOW_AGE",
    "NOT_APPLICABLE",
    "BELOW_DRENCH_AGE",
    "FULL_COMBINATION",
    "ALREADY_DOSED",
    "BOOSTER_NOT_DUE",
    "COURSE_COMPLETE",
    "FIRST_DRENCH_RECENT",
    "BAKRID_HOLD",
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
# Repair 5: a duty the system closed because every goat it still names has been
# done (sampled, treated, or no longer needs it); a person's own Done never
# carries a closure.
ANSWERED_CLOSURE = "answered"
# Repair 7: a treatment duty whose every goat somebody left out: it asks nobody
# and closes at once, skipped by the system with their reasons.
LEFT_OUT_CLOSURE = "left_out"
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


# In a class with a field named ``date`` the type goes by this name.
Day = date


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
    # FIRST_DRENCH_RECENT when only her last closantel or oxyclozanide keeps her
    # off the shed's re-drench: the day of her own (repair 6).
    own_from: Day | None = None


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
    # Repair 5 (IR31): the drug groups her cautions told the crew to leave out
    # (services/drench_exclusions): they count as given.
    withheld: frozenset[str] = frozenset()

    def gives(self, substances: Collection[str]) -> bool:
        return bool(self.given & frozenset(substances))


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
    the substances each gave her, those of the registered products left out
    for her on it (omitted_products), and the drug groups a caution told the
    crew to leave out (IR31: stored when it was saved, or standing on today's
    facts)."""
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
                HealthEvent.withheld_classes,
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
    for event_id, animal_id, day, substances, product_name, batch_id, withheld in rows:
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
                frozenset(str(group) for group in withheld or ()),
            )
        )
    return await _with_todays_marks(db, farm_id, found)


async def _with_todays_marks(
    db: AsyncSession, farm_id: int, doses: dict[int, list[_DrenchDose]]
) -> dict[int, list[_DrenchDose]]:
    """IR31: a drench of two or three groups, not whole by what was stored with
    it, is read again with the cautions standing on today's facts (a pregnancy
    entered late). None is read twice for a drench already whole."""
    from .drench_exclusions import given_groups, withheld_groups

    every = frozenset(ANTHELMINTIC_CLASSES)
    partial = {
        (animal_id, dose.day): dose.given
        for animal_id, own in doses.items()
        for dose in own
        if len(given_groups(dose.given)) >= 2
        and given_groups(dose.given | dose.omitted) | dose.withheld < every
    }
    if not partial:
        return doses
    standing = await withheld_groups(db, farm_id, partial)
    return {
        animal_id: [
            replace(dose, withheld=dose.withheld | standing[(animal_id, dose.day)])
            if (animal_id, dose.day) in standing
            else dose
            for dose in own
        ]
        for animal_id, own in doses.items()
    }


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


def full_combination(
    key: str, dose: _DrenchDose, *, oxyclozanide: bool = False, fluke: bool = False
) -> bool:
    """R8 (2): ``dose`` gave her every class the drench step ``key`` gives (the
    four groups; triclabendazole for the fluke drench and a goat's own fluke
    catch-up, ``fluke``), a class a medicine caution left out for her (an
    omitted product, or a withheld group: services/drench_exclusions) counted
    as given. A flukicide alone is never the four-drug drench."""
    if key == _FLUKE_DRENCH_KEY or fluke:
        return _FLUKE_SUBSTANCE in dose.given or _FLUKE_SUBSTANCE in dose.omitted
    if key not in _FOUR_GROUP_DRENCH_KEYS:
        return False
    given = drench_classes(dose.given | dose.omitted, oxyclozanide=oxyclozanide)
    return bool(given) and given | dose.withheld >= frozenset(ANTHELMINTIC_CLASSES)


def gives_full_combination(task: Task, dose: _DrenchDose) -> bool:
    """full_combination for a drench step (its key and its oxyclozanide and
    fluke args)."""
    args = task.title_args or {}
    return full_combination(
        task.title_key or "",
        dose,
        oxyclozanide=bool(args.get("oxyclozanide")),
        fluke=bool(args.get("fluke")),
    )


def count_moving(dose: _DrenchDose) -> bool:
    """Repair 1 (IR6, RB-44): whether a farm drench moves her worm-count
    floor: it gives a roundworm drug group (drench_classes; a flukicide-only
    drug, triclabendazole or oxyclozanide alone, never does), or the record
    names no recognised substance (a drench recorded by text alone counts as
    one)."""
    return bool(drench_classes(dose.given)) or not dose.given


def protocol_drench(dose: _DrenchDose, batch_id: int | None) -> bool:
    """The one test of the quarantine's own four-drug drench (repair 5: the
    planner, the vaccine spacing, the lists and the count story all read it):
    a count-moving drench recorded through her batch (a drench step or
    catch-up: a batch-scope record), or giving the full re-drench combination
    (R8 (2)). A flukicide alone moves no count, so it never is one."""
    return count_moving(dose) and (
        (batch_id is not None and dose.purchase_batch_id == batch_id)
        or full_combination("quarantine_redrench", dose)
        or full_combination("quarantine_redrench", dose, oxyclozanide=True)
    )


def salicylanilide_clear_from(doses: Sequence[_DrenchDose], *, before: date | None = None) -> date:
    """IR43 (Q18): the first day she may have closantel or oxyclozanide again,
    21 days after her last (``before``: of the doses given before that day)."""
    days = [
        dose.day
        for dose in doses
        if dose.gives(SALICYLANILIDES) and (before is None or dose.day < before)
    ]
    return max(days) + timedelta(days=SALICYLANILIDE_REPEAT_MIN_DAYS) if days else date.min


def redrench_too_soon(
    doses: Sequence[_DrenchDose], batch_id: int, on: date
) -> tuple[date, date | None] | None:
    """The day of the dose that keeps her off a re-drench on ``on``, and the day
    of her own instead: her first four drugs, under 14 days old (no day: the
    count that judges them is not due, and decides), or her last salicylanilide,
    under 21 days old. None: she may have it."""
    first = next((dose.day for dose in doses if protocol_drench(dose, batch_id)), None)
    if first is not None and first < on < first + timedelta(days=POST_DRENCH_COUNT_DAYS):
        return first, None
    clear = salicylanilide_clear_from(doses, before=on)
    if clear > on:
        return clear - timedelta(days=SALICYLANILIDE_REPEAT_MIN_DAYS), clear
    return None


def coming_drenches(task: Task, duty: DutyList, today: date) -> dict[int, date]:
    """The day each goat is still to be drenched by a PENDING drench step
    (``duty``: its list on max(today, its due day)): its due day, one that has
    passed included (a fluke drench or a re-drench not given yet is still owed);
    or, for a goat only her last closantel keeps off the shed's re-drench, the
    day of her own, which is booked once the shed's is given. The one answer the
    dose plan and the record forms read for the week between a drench and a live
    vaccine (R11, I5). Her first four drugs, once overdue, are the rule's own
    owed drench (her protocol drench: vaccine_deferrals), never read here."""
    if task.due_date < today and not is_conditional_drench(task):
        return {}
    return {
        **dict.fromkeys(duty.listed_ids, task.due_date),
        **{
            animal_id: left.own_from
            for animal_id, left in duty.not_listed.items()
            if left.own_from is not None
        },
    }


async def bakrid_males(
    db: AsyncSession, farm_id: int, animals: Sequence[Animal], dose_day: date
) -> frozenset[int]:
    """CAL-BAKRID: the males of a Bakrid's lot that triclabendazole's meat
    withdrawal from ``dose_day`` would still hold on Bakrid day."""
    from .bakrid_guard import qurbani_cohort, withdrawal_hold_bakrid

    males = [animal.id for animal in animals if animal.sex == "M"]
    if not males:
        return frozenset()
    festival = withdrawal_hold_bakrid(
        dose_day, MEDICINE_MEAT_WITHDRAWAL_DAYS[(_FLUKE_SUBSTANCE, None)]
    )
    if festival is None:
        return frozenset()
    return frozenset(
        int(animal_id)
        for animal_id in (
            await db.execute(
                select(Animal.id).where(
                    Animal.farm_id == farm_id, Animal.id.in_(males), qurbani_cohort(festival)
                )
            )
        ).scalars()
    )


def drench_trigger(task: Task, batch: PurchaseBatch, timezone_name: str) -> date:
    """The day a drench step's full-combination test counts from (R8 (2)):
    ``title_args.trigger_on`` when the step carries one (repair 1, IR17: a
    re-drench from the failing count's sample day + 1, a fluke drench from
    the pool's, a goat's own re-drench or fluke catch-up from hers); else the
    day after the purchase for the day-4 drench and a plain drench catch-up
    (a dose dated on the purchase day never exempts, R8 (4)); a re-drench or
    fluke drench without one counts from its due date (never the wall-clock
    creation time)."""
    del timezone_name
    stored = _iso((task.title_args or {}).get("trigger_on"))
    if stored is not None:
        return stored
    if task.title_key in ("quarantine_redrench", _FLUKE_DRENCH_KEY):
        return task.due_date
    return batch.date + timedelta(days=1)


def is_redrench_step(task: Task) -> bool:
    """The re-drench after a failed worm count, or a goat's own re-drench
    catch-up (R18 (2))."""
    return task.title_key == "quarantine_redrench" or (
        task.title_key == "quarantine_drench_catch_up"
        and bool((task.title_args or {}).get("redrench"))
    )


def is_conditional_drench(task: Task) -> bool:
    """The fluke drench, the re-drench, or goats' own catch-up of either."""
    args = task.title_args or {}
    return task.title_key == _FLUKE_DRENCH_KEY or is_redrench_step(task) or bool(args.get("fluke"))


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
    *,
    batch: PurchaseBatch | None = None,
) -> DutyList:
    """The step's list on ``dose_day`` from ``quarantine`` (the batch's ACTIVE
    goats in QUARANTINE, in id order: the writer passes its locked rows). See
    the module docstring for the reasons. A duty that is no v2 step keeps
    hfu-17's rule (a single-programme vaccine duty leaves out a goat dosed
    with its vaccine since arrival). ``batch``: of a step not booked yet, which
    links to none (quarantine_drench_chains asks whom it would list)."""
    step = step_of(task)
    if batch is None and task.purchase_batch_id:
        batch = await db.get(PurchaseBatch, task.purchase_batch_id)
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
        # Repair 4 (R8 (2), R18 (2)): a re-drench's trigger is the day after
        # the failing sample, so a drench given on the sample's own day (the
        # count read on the farm that morning) is read too: hers when it was a
        # re-drench, else marked.
        redrench = is_redrench_step(task)
        shown_from = trigger - timedelta(days=1) if redrench else trigger
        drenches = await farm_drench_doses(
            db,
            task.farm_id,
            ids,
            # A re-drench also needs her earlier protocol drench.
            since=batch.date + timedelta(days=1) if redrench else trigger,
            upto=dose_day,
        )
        # Repair 5: the fluke drench given only to be safe (no eggs found)
        # leaves out a male of Bakrid's lot.
        held_for_bakrid = (
            await bakrid_males(db, task.farm_id, candidates, dose_day)
            if (task.title_args or {}).get("baseline_missed")
            else frozenset()
        )
        for animal in candidates:
            reached = drench_age_from(quarantine_dob(animal))
            if reached is not None and dose_day < reached:
                not_listed[animal.id] = LeftOut(
                    animal.id, animal.tag_number, "BELOW_DRENCH_AGE", "Deworming", reached
                )
                continue
            every = drenches.get(animal.id, [])
            own = [dose for dose in every if dose.day >= shown_from]
            # Repair 5 (IR32): her first four drugs are no re-drench, whenever
            # the failing sample was taken.
            first = next((dose.day for dose in every if protocol_drench(dose, batch.id)), None)
            full = next(
                (
                    dose
                    for dose in reversed(own)
                    if gives_full_combination(task, dose)
                    and (not redrench or (first is not None and first < dose.day))
                ),
                None,
            )
            if full is not None:
                not_listed[animal.id] = LeftOut(
                    animal.id, animal.tag_number, "FULL_COMBINATION", "Deworming", full.day
                )
                continue
            if animal.id in held_for_bakrid:
                not_listed[animal.id] = LeftOut(
                    animal.id, animal.tag_number, "BAKRID_HOLD", "Deworming", None
                )
                continue
            recent = redrench_too_soon(every, batch.id, dose_day) if redrench else None
            if recent is not None:
                dosed_on, own_from = recent
                not_listed[animal.id] = LeftOut(
                    animal.id,
                    animal.tag_number,
                    "FIRST_DRENCH_RECENT",
                    "Deworming",
                    dosed_on,
                    own_from,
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


async def goats_left_since(
    db: AsyncSession, farm_id: int, purchase_batch_id: int, on: date
) -> list[Animal]:
    """The batch's goats that were in the shed on ``on`` and are not in it now
    (dead, sold, culled or released since), in id order: a form for work done
    that day may still name them, and never waits for them (IR35)."""
    from .bars import ward_stays

    gone = list(
        (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == farm_id,
                    Animal.purchase_batch_id == purchase_batch_id,
                    or_(
                        Animal.status != AnimalStatus.ACTIVE.value,
                        Animal.current_bucket != Bucket.QUARANTINE.value,
                    ),
                )
                .order_by(Animal.id)
                .limit(MAX_BATCH_COUNT)
            )
        ).scalars()
    )
    stays = await ward_stays(db, farm_id, gone)
    return [
        goat
        for goat in gone
        if any(stay.start <= on <= (stay.end or date.max) for stay in stays.get(goat.id, ()))
    ]


async def step_untouched(db: AsyncSession, task: Task) -> bool:
    """A PENDING step with nothing recorded against it: no completion facts,
    no live sample taken through it (IR1: a goat bled is work done), no
    fitness mark on it and no deferral row of it (a goat-list step the planner
    may re-date or merge into)."""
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
    if marked or await sampled_through(db, task):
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


async def sampled_through(db: AsyncSession, task: Task) -> set[int]:
    """The goats with a live sample, or a 'no sample today' row, recorded
    through this duty (a pool counts for each goat it names)."""
    found: set[int] = set()
    for animal_id, members in (
        await db.execute(
            select(AnimalTestSample.animal_id, AnimalTestSample.pool_animal_ids).where(
                AnimalTestSample.farm_id == task.farm_id,
                AnimalTestSample.task_id == task.id,
                AnimalTestSample.voided_at.is_(None),
            )
        )
    ).all():
        found |= {int(animal_id)} if animal_id is not None else {int(item) for item in members}
    return found


async def _lock_batch(db: AsyncSession, batch: PurchaseBatch) -> None:
    """The batch's row, after the farm's ward (``lock_quarantine``, which every
    caller has taken for the batches in the shed; IR36)."""
    await lock_quarantine(db, batch.farm_id, batch.id)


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
    variant = (bool(args.get("redrench")), bool(args.get("fluke")))
    for task in await pending_steps(db, batch, key, due=due):
        if not await step_untouched(db, task):
            continue
        if bool((task.title_args or {}).get("late_drench")) != planner_owned:
            # INV7: one owner per row: a planner-owned drench booking
            # (late_drench) and the record route's not-drinking drench never
            # share a row, so the planner's re-plan never drops her.
            continue
        found = task.title_args or {}
        if (bool(found.get("redrench")), bool(found.get("fluke"))) != variant:
            # Repair 1 (D5): a re-drench or fluke catch-up never shares a row
            # with a plain one (each gives other drugs).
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


_SAMPLE_FORM_KEYS: frozenset[str] = frozenset(
    key
    for key, step in QUARANTINE_STEP_BY_KEY.items()
    if step.close == QuarantineStepClose.SAMPLES_FORM
)


def _goat_list_keys() -> list[str]:
    return sorted(
        key
        for key, step in QUARANTINE_STEP_BY_KEY.items()
        if step.kind == QuarantineStepKind.GOAT_LIST
    )


def goats_gone(task: Task, left: Collection[int] = ()) -> list[int]:
    """The goats a sample duty of several goats asked until they left the shed
    (its ``gone_ids``, and ``left`` since): it waits for them no more, but a
    sample taken before they left may still be entered through it (IR35)."""
    raw = (task.title_args or {}).get("gone_ids")
    before = {item for item in raw if isinstance(item, int)} if isinstance(raw, list) else set()
    return sorted(before | set(left))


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
    (iii) a worm-count step whose goats still there all gave their sample
          through it (the others died or left, repair 5): system DONE, naming
          only them; one a person sent back is left to the crew;
    (iv) otherwise it names only the goats still there whose dose is still
         owed (title_args and its English title), so a tablet title never
         asks a second dose.

    The steps of the one settle step (services/quarantine_wants.OWNED_KEYS)
    are closed by it, never here; scheduled steps are never touched. Returns
    the ids of the steps it closed or trimmed."""
    from .quarantine_wants import OWNED_KEYS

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
    steps = [
        task
        for task in steps
        if task.title_key not in OWNED_KEYS or (task.title_args or {}).get("kind") == "FEC_POOLED"
    ]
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
        if task.title_key in _SAMPLE_FORM_KEYS and set(here) != set(named):
            gone = goats_gone(task, set(named) - set(here))
            task.title_args = {**(task.title_args or {}), "gone_ids": gone}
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
        if task.title_key in _SAMPLE_FORM_KEYS and set(here) != set(named):
            sampled = await sampled_through(db, task)
            if set(here) <= sampled and task.rejected_at is None:
                _set_goats(task, batch, sorted(here.items()))
                task.status = TaskStatus.DONE.value
                task.completed_at = utcnow()
                task.completed_by_id = None
                task.title_args = {**(task.title_args or {}), "closure": ANSWERED_CLOSURE}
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


# ---------------------------------------------------------------------------
# quarantine-v2 round B: steps a record or a result asks for (the arrival
# check's findings, a result's next sample or treatment). Each names its
# causes in title_args ``sources`` ("inspection:<id>", "result:<id>",
# "sample:<id>", "step:<task id>", "retain:<animal id>", "cadence", the
# derived "counts" and "case:<animal id>"), with ``source`` kept as the first
# for older readers (repair 1, IR1). A void of a cause removes that cause
# only; a step is system-skipped once no cause is left and nothing was
# recorded against it (R38 (1), QV-T03).
# ---------------------------------------------------------------------------
SOURCE_VOIDED_SKIP_REASON = "The record or result that asked for it was corrected"


def task_sources(task: Task) -> list[str]:
    """The causes a step or duty names (``sources``, else ``source``)."""
    args = task.title_args or {}
    raw = args.get("sources")
    if isinstance(raw, list):
        found = [str(item) for item in raw if isinstance(item, str) and item]
        if found:
            return found
    single = args.get("source")
    return [single] if isinstance(single, str) and single else []


def set_task_sources(task: Task, sources: Sequence[str]) -> None:
    """Write a task's causes (``source`` stays the first)."""
    ordered = list(dict.fromkeys(sources))
    args = dict(task.title_args or {})
    args["sources"] = ordered
    if ordered:
        args["source"] = ordered[0]
    else:
        args.pop("source", None)
    task.title_args = args


def system_skip(task: Task, reason: str) -> None:
    """Close a PENDING step as SKIPPED by the system (no person)."""
    task.status = TaskStatus.SKIPPED.value
    task.skipped_by_id = None
    task.skipped_at = utcnow()
    task.skip_reason = reason[:255]


def retitle_step(task: Task, batch: PurchaseBatch) -> None:
    """Re-render a step's title_args and English title from its key and its
    args (a variant's clause follows its flag: models/helpers
    quarantine_step_spec)."""
    named = _named_tags(task)
    spec = quarantine_step_spec(
        batch,
        task.title_key or "",
        task.due_date,
        animals=sorted(named.items()),
        extra={
            name: value
            for name, value in (task.title_args or {}).items()
            if name not in ("batch_id", "day", "due_date", "animal_ids", "tags")
        },
    )
    task.title_args = spec["title_args"]
    task.title = spec["title"]


async def ward_goats(db: AsyncSession, farm_id: int, *, lock: bool = False) -> list[Animal]:
    """Every ACTIVE goat in the quarantine shed, whatever its batch (a WARD
    step's list, R58), in id order (locked FOR UPDATE when ``lock``)."""
    statement = (
        select(Animal)
        .where(
            Animal.farm_id == farm_id,
            Animal.status == AnimalStatus.ACTIVE.value,
            Animal.current_bucket == Bucket.QUARANTINE.value,
        )
        .order_by(Animal.id)
        .limit(MAX_BATCH_COUNT * 4)
    )
    if lock:
        statement = statement.with_for_update()
    return list((await db.execute(statement)).scalars())


async def add_sourced_goat_step(
    db: AsyncSession,
    batch: PurchaseBatch,
    key: str,
    due: date,
    animals: Sequence[tuple[int, str]],
    *,
    source: str,
    **args: object,
) -> Task | None:
    """A GOAT_LIST step of ``batch`` due on ``due`` naming ``animals``,
    merged into the PENDING untouched step of that key and due date that
    names ``source`` among its causes (never across causes: a void of one
    cause must not drop another's goats), else a new protocol step. Under the
    batch row lock. None when ``animals`` is empty."""
    if not animals:
        return None
    await _lock_batch(db, batch)
    await db.flush()
    for task in await pending_steps(db, batch, key, due=due):
        if source not in task_sources(task):
            continue
        if not await step_untouched(db, task):
            continue
        named = _named_tags(task)
        merged = dict(named)
        merged.update(dict(animals))
        changed = set(merged) != set(named)
        for name, value in args.items():
            if (task.title_args or {}).get(name) != value:
                task.title_args = {**(task.title_args or {}), name: value}
                changed = True
        if changed:
            _set_goats(task, batch, sorted(merged.items()))
            await db.flush()
        return task
    spec = quarantine_step_spec(
        batch, key, due, animals=animals, extra={"source": source, "sources": [source], **args}
    )
    task = await _add_protocol_task(db, batch, spec)
    await db.flush()
    return task


# ---------------------------------------------------------------------------
# Round B, repair 4 (R57, R58): the shed's own steps
#
# A WARD step (the skin treatment and its repeat) lists every goat in the
# quarantine shed, but the row is linked to one batch, the one whose check
# booked it (round C's ward cycle will own it). So its closure and the release
# read the shed, not that batch: it outlives the batch it is linked to while
# another batch has goats in the shed, and while it is PENDING no batch of the
# shed is released (R58 (3): each goat in the ward from the first treatment
# day needs both treatments before release).
# ---------------------------------------------------------------------------
WARD_STEP_KEYS: frozenset[str] = frozenset(
    key for key, step in QUARANTINE_STEP_BY_KEY.items() if step.scope == QuarantineStepScope.WARD
)
WARD_STEP_MOVED_SKIP_REASON = (
    "Batch #{old} has no goat left in the quarantine shed: this shed-wide duty goes on under "
    "batch #{new}"
)


async def pending_ward_steps(
    db: AsyncSession, farm_id: int, *, not_batch_id: int | None = None, lock: bool = False
) -> list[Task]:
    """The farm's PENDING shed-wide steps, oldest first (``not_batch_id``:
    those linked to another batch)."""
    conditions: list[ColumnElement[bool]] = [
        Task.farm_id == farm_id,
        Task.title_key.in_(sorted(WARD_STEP_KEYS)),
        Task.status == TaskStatus.PENDING.value,
        Task.purchase_batch_id.is_not(None),
    ]
    if not_batch_id is not None:
        conditions.append(Task.purchase_batch_id != not_batch_id)
    statement = select(Task).where(*conditions).order_by(Task.id)
    if lock:
        statement = statement.with_for_update()
    return list((await db.execute(statement)).scalars())


async def _batches_in_the_shed(
    db: AsyncSession, farm_id: int, *, except_batch_id: int
) -> list[PurchaseBatch]:
    """The other batches with a goat of theirs still in the shed (a bought
    one, or a kid born there to one of them), in id order."""
    return list(
        (
            await db.execute(
                select(PurchaseBatch)
                .where(
                    PurchaseBatch.farm_id == farm_id,
                    PurchaseBatch.id != except_batch_id,
                    _batch_in_the_shed(),
                )
                .order_by(PurchaseBatch.id)
            )
        ).scalars()
    )


async def _check_batches(db: AsyncSession, farm_id: int, task: Task) -> set[int]:
    """The batches whose arrival check a shed-wide step names among its
    causes; a repeat names the treatment it repeats, whose causes are read."""
    from ..models import QuarantineInspection

    causes = set(task_sources(task))
    for cause in list(causes):
        kind, _, number = cause.partition(":")
        if kind == "step" and number.isdigit():
            first = await db.get(Task, int(number))
            if first is not None and first.farm_id == farm_id:
                causes |= set(task_sources(first))
    checks = [
        int(number)
        for kind, _, number in (cause.partition(":") for cause in causes)
        if kind == "inspection" and number.isdigit()
    ]
    if not checks:
        return set()
    return {
        int(batch_id)
        for batch_id in (
            await db.execute(
                select(QuarantineInspection.purchase_batch_id).where(
                    QuarantineInspection.farm_id == farm_id,
                    QuarantineInspection.id.in_(checks),
                    QuarantineInspection.voided_at.is_(None),
                )
            )
        ).scalars()
    }


async def rehome_ward_steps(db: AsyncSession, batch: PurchaseBatch) -> list[int]:
    """``batch`` has no goat left in the shed: its PENDING shed-wide steps go
    on under another batch still there, one whose own arrival check is a cause
    first (IR1: a duty is dropped only when nothing asks for it any more). The
    batch link of a step is written once (services/_common._add_protocol_task),
    so the step is made again for that batch with its due date, causes and
    left-out goats, and the old row is system-skipped naming where it went.
    Nothing moves when no other batch is in the shed. Returns the new ids. The
    caller holds the emptied batch's row; the new batch's row is locked before
    the steps (Animal -> Batch -> Task)."""
    linked = [
        task
        for task in await pending_ward_steps(db, batch.farm_id)
        if task.purchase_batch_id == batch.id
    ]
    if not linked:
        return []
    asking: set[int] = set()
    for task in linked:
        asking |= await _check_batches(db, batch.farm_id, task)
    home: PurchaseBatch | None = None
    for other in sorted(
        await _batches_in_the_shed(db, batch.farm_id, except_batch_id=batch.id),
        key=lambda found: (found.id not in asking, found.id),
    ):
        await _lock_batch(db, other)
        # A departure that held it may have emptied it meanwhile.
        still = await _batches_in_the_shed(db, batch.farm_id, except_batch_id=batch.id)
        if any(found.id == other.id for found in still):
            home = other
            break
    if home is None:
        return []
    moved: list[int] = []
    for task in await pending_ward_steps(db, batch.farm_id, lock=True):
        if task.purchase_batch_id != batch.id:
            continue
        spec = quarantine_step_spec(
            home,
            task.title_key or "",
            task.due_date,
            extra={
                name: value
                for name, value in (task.title_args or {}).items()
                if name not in ("batch_id", "day", "due_date")
            },
        )
        again = await _add_protocol_task(db, home, spec)
        system_skip(task, WARD_STEP_MOVED_SKIP_REASON.format(old=batch.id, new=home.id))
        await db.flush()
        moved.append(again.id)
    return moved


# ---------------------------------------------------------------------------
# Repair 1 (IR15, R89): the arrival group and its locks
# ---------------------------------------------------------------------------
def _occupied_batch() -> ColumnElement[bool]:
    return (
        select(Animal.id)
        .where(
            Animal.farm_id == PurchaseBatch.farm_id,
            Animal.purchase_batch_id == PurchaseBatch.id,
            Animal.status == AnimalStatus.ACTIVE.value,
            Animal.current_bucket == Bucket.QUARANTINE.value,
        )
        .correlate(PurchaseBatch)
        .exists()
    )


async def arrival_day_batches(db: AsyncSession, batch: PurchaseBatch) -> list[PurchaseBatch]:
    """Every batch the farm bought on this batch's day, in id order, whatever
    is left of it in the ward (repair 2, D4): the evidence the worm-count
    story reads (services/quarantine_counts). A goat whose count found worms
    exposed the whole arrival group in the shed (R18 (2)), and her count after
    the re-drench made her meat only (R35), whether she or her batch is still
    there or not, so a batch that emptied (its goats dead, sold, culled or
    released) keeps its goats' counts and drenches in the story. Reading only:
    the locks and the re-plans stay with ``arrival_group``."""
    return list(
        (
            await db.execute(
                select(PurchaseBatch)
                .where(PurchaseBatch.farm_id == batch.farm_id, PurchaseBatch.date == batch.date)
                .order_by(PurchaseBatch.id)
            )
        ).scalars()
    )


async def arrival_group(db: AsyncSession, batch: PurchaseBatch) -> list[PurchaseBatch]:
    """OD-3's batch: every app batch of the farm bought on this batch's day
    with a goat still ACTIVE in QUARANTINE, in id order (``batch`` itself
    always among them): the batches a write locks and re-plans (an emptied
    one has no goat to dose or count). The count story reads every batch of
    that day instead (``arrival_day_batches``)."""
    return list(
        (
            await db.execute(
                select(PurchaseBatch)
                .where(
                    PurchaseBatch.farm_id == batch.farm_id,
                    PurchaseBatch.date == batch.date,
                    or_(PurchaseBatch.id == batch.id, _occupied_batch()),
                )
                .order_by(PurchaseBatch.id)
            )
        ).scalars()
    )


# Repair 5 (R89, IR15, IR36): the farm's quarantine ward. Every write that may
# change what a goat in the shed needs takes this transaction lock after the
# goats it acts for and before any batch or quarantine duty row, then the row of
# every batch with a goat in the shed, in ascending id: queue mutex -> animals ->
# ward -> batches -> duties. Two settles of one farm so never wait for each
# other's rows. The batch rows are held FOR NO KEY UPDATE: writers of a batch
# queue on them, while the foreign key of a record or duty another request adds
# to that batch never waits (and so never crosses).
WARD_LOCK_NAMESPACE = 4722


def _batch_in_the_shed() -> ColumnElement[bool]:
    """A batch with a goat of its own, or a kid born there to one, in the shed."""
    kid, dam = aliased(Animal), aliased(Animal)
    return or_(
        _occupied_batch(),
        select(kid.id)
        .join(dam, and_(dam.farm_id == kid.farm_id, dam.id == kid.dam_id))
        .where(
            kid.farm_id == PurchaseBatch.farm_id,
            kid.purchase_batch_id.is_(None),
            kid.status == AnimalStatus.ACTIVE.value,
            kid.current_bucket == Bucket.QUARANTINE.value,
            dam.purchase_batch_id == PurchaseBatch.id,
        )
        .correlate(PurchaseBatch)
        .exists(),
    )


async def lock_quarantine(db: AsyncSession, farm_id: int, *batch_ids: int | None) -> None:
    """Take the farm's ward lock, then the row of every batch in the shed (and
    of ``batch_ids``: a batch the caller acts for that may have emptied). The
    caller already holds the goats it acts for, and holds no batch or duty row
    yet. Taking it again in the same transaction waits for nothing."""
    await db.execute(
        select(func.pg_advisory_xact_lock(literal(WARD_LOCK_NAMESPACE), literal(farm_id)))
    )
    await db.execute(
        select(PurchaseBatch.id)
        .where(
            PurchaseBatch.farm_id == farm_id,
            or_(
                _batch_in_the_shed(),
                PurchaseBatch.id.in_([batch_id for batch_id in batch_ids if batch_id] or [0]),
            ),
        )
        .order_by(PurchaseBatch.id)
        .with_for_update(key_share=True)
    )


async def try_lock_quarantine(db: AsyncSession, farm_id: int) -> bool:
    """``lock_quarantine`` for a sweep, which never waits: False when another
    request holds the ward or one of its batches (the next sweep takes it)."""
    taken = (
        await db.execute(
            select(func.pg_try_advisory_xact_lock(literal(WARD_LOCK_NAMESPACE), literal(farm_id)))
        )
    ).scalar_one()
    if not taken:
        return False
    where = (PurchaseBatch.farm_id == farm_id, _batch_in_the_shed())
    held = set(
        (
            await db.execute(
                select(PurchaseBatch.id)
                .where(*where)
                .order_by(PurchaseBatch.id)
                .with_for_update(key_share=True, skip_locked=True)
            )
        ).scalars()
    )
    every = set((await db.execute(select(PurchaseBatch.id).where(*where))).scalars())
    return held == every


async def free_goats(db: AsyncSession, farm_id: int, animal_ids: Collection[int]) -> set[int]:
    """Those of these goats no other request holds (IR36): a row that refers to
    a goat waits for whoever holds hers, so the settle step writes only for
    these; the next settle writes for the others."""
    wanted = sorted(set(animal_ids))
    if not wanted:
        return set()
    return {
        int(animal_id)
        for animal_id in (
            await db.execute(
                select(Animal.id)
                .where(Animal.farm_id == farm_id, Animal.id.in_(wanted))
                .order_by(Animal.id)
                .with_for_update(read=True, key_share=True, skip_locked=True, of=Animal)
            )
        ).scalars()
    }


async def lock_arrival_group(
    db: AsyncSession, farm_id: int, batch_id: int | None, *, also: Collection[int] = ()
) -> list[PurchaseBatch]:
    """R89 for every write the settle step follows: the ACTIVE goats of every
    batch of the arrival group, and the goats of ``also`` (wherever they are),
    in ascending id, then the ward and its batch rows in ascending id
    (``lock_quarantine``). Returns the group."""
    batch = (
        (
            await db.execute(
                select(PurchaseBatch).where(
                    PurchaseBatch.farm_id == farm_id, PurchaseBatch.id == batch_id
                )
            )
        ).scalar_one_or_none()
        if batch_id is not None
        else None
    )
    group = await arrival_group(db, batch) if batch is not None else []
    ids = [member.id for member in group]
    await db.execute(
        select(Animal.id)
        .where(
            Animal.farm_id == farm_id,
            or_(
                and_(
                    Animal.purchase_batch_id.in_(ids or [0]),
                    Animal.status == AnimalStatus.ACTIVE.value,
                ),
                Animal.id.in_(sorted(set(also)) or [0]),
            ),
        )
        .order_by(Animal.id)
        .with_for_update()
    )
    await lock_quarantine(db, farm_id, *ids)
    return group
