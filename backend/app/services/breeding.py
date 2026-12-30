"""Breeding."""

import logging
from collections.abc import Collection, Sequence
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    BREEDING_READY_BUCKETS,
    BUCK_DOE_RATIO,
    MAX_TASK_TITLE_LENGTH,
    PREGNANCY_LOSS_CAUSES,
    QUARANTINE_REST_TITLE_KEY,
    Animal,
    AnimalStatus,
    BreedingAuditAction,
    BreedingMethod,
    BreedingOutcome,
    BreedingRecord,
    BreedingRecordAudit,
    Bucket,
    BucketMove,
    Farm,
    HealthEvent,
    KiddingRecord,
    MovementRestrictionAction,
    ServiceOrigin,
    Task,
    TaskCategory,
    TaskStatus,
    WeightRecord,
    expected_kidding_date,
    live_health_event,
    planned_ultrasound_date,
)
from ..models.helpers import herd_recorded_service_clause
from ..models.species import GOAT_PROFILE
from ..utils import DEFAULT_BUSINESS_TIMEZONE, add_months, today, utcnow
from ._common import (
    REBREED_AFTER_RESTING_DAYS,
    _add_task,
    _clear_task_rejection,
    _kidding_record_of,
    _load_doe,
    _pending_tasks_for,
    _schedule_rebreed,
)
from .animals import (
    AwaitsQuarantineReleaseError,
    awaits_batch_release,
    move_animal,
    pending_batch_release_clause,
)
from .health import (
    ET_COURSE_BOOSTER_MIN_GAP_DAYS,
    ET_REPEAT_WINDOW_DAYS,
    ET_TEMPLATE,
    PRE_KIDDING_BOOSTER_TITLE_KEY,
    PRE_KIDDING_VACCINE_TITLE,
    et_dose_dates,
)
from .kidding import LitterSizeError
from .vaccine_deferrals import LatePregnantLook


class BreedingChronologyError(ValueError):
    """A breeding date that predates a participant's recorded birth or
    purchase date.

    A deterministic chronology fact about the request, not a raced lifecycle
    state — routers map it to 422 like every other chronology fence, while
    genuine state conflicts stay 409.
    """


class RecheckDateError(ValueError):
    """A recheck's scan date or check-again date outside its window
    (breeding-04): before the service, on or after the last day a recheck
    may be planned for, or a check-again day not after the scan.

    A deterministic fact about the request's own dates — routers map it to
    422; a recheck refused by the record's state stays a 409.
    """


logger = logging.getLogger(__name__)

# "pregnancy_record" lists the does a pregnancy from an off-farm or
# unrecorded service can be recorded for (breeding-01). "herd_sire_of_record"
# lists the males the owner can name as the sire of such a pregnancy: every
# male of the farm born before the estimated service date and in the herd on
# it, with none of the mating gates (breeding-fu-01).
BreedingCandidateKind = Literal["doe", "buck", "pregnancy_record", "herd_sire_of_record"]

# Upper bound of BreedingRecord.heat_cycle_number (ck_breeding_records_heat_cycle
# and the BreedingCreateIn Field bound both cap the column at 99).
MAX_HEAT_CYCLE_NUMBER = 99

# Oestrous biology bounds for a NOT-pregnant result. The standing heat that
# carried the service itself extends at most ~a day past the breeding date,
# and the next heat cannot return before ~18 days (the cycle is ~21). A
# negative result inside the gap between those bounds asserts an observation
# ("seen back in standing heat") that cannot physically have happened.
STANDING_HEAT_DAYS = 1
EARLIEST_RETURN_TO_HEAT_DAYS = 18

# Gestation-day-100 ration step-up prompt: due EKD − 50 (== breeding +
# pregnancy_late_day for the goat profile). Derived from the profile so the
# generator here and the completion guard in services/tasks.py can never
# disagree about which day the duty stands for.
PREGNANCY_LATE_MOVE_DAYS_BEFORE_EKD = GOAT_PROFILE.gestation_days - GOAT_PROFILE.pregnancy_late_day
# Gestation day of the DELIVERY move (EKD - 15 = day 135 for goats).
DELIVERY_MOVE_GESTATION_DAY = GOAT_PROFILE.gestation_days - GOAT_PROFILE.prepartum_move_lead_days

# Pre-kidding ET+TT: the first dose is due 40 days before the expected
# kidding and its booster 25 days before, 15 days apart (the seeded template
# promises two doses 15 days apart). The scan path dates them exactly there.
PRE_KIDDING_VACCINE_LEAD_DAYS = 40
PRE_KIDDING_BOOSTER_LEAD_DAYS = 25
PRE_KIDDING_BOOSTER_GAP_DAYS = PRE_KIDDING_VACCINE_LEAD_DAYS - PRE_KIDDING_BOOSTER_LEAD_DAYS
# breeding-01: a pregnancy recorded late (a doe bought in kid) dates no duty in
# the past. Its booster still follows the first dose by the template's 15 days,
# and is dropped when that would leave it inside the last 14 days before the
# expected kidding, too late to raise the colostrum's antibodies (vet sign-off
# item, docs/clinical-signoff.md).
PRE_KIDDING_BOOSTER_MIN_LEAD_DAYS = 14

# breeding-01: the earliest a pregnancy can be confirmed after its service
# (transrectal ultrasound from about day 25). A "confirmation" closer to the
# estimated service date describes no observable pregnancy.
MIN_CONFIRMATION_GESTATION_DAYS = 25

# breeding-04: a pregnancy check that could not tell (an inconclusive scan) is
# checked again RECHECK_DEFAULT_DAYS after that scan, and never later than
# gestation day RECHECK_LATEST_GESTATION_DAY: transabdominal scanning is about
# 87.5% accurate at days 25-28 and close to certain from day 35-45 (Mali et
# al. 2019; Merck Vet Manual), so by day 60 a scan answers pregnant or not and
# the service must not stay open on "not sure". Both numbers are domain
# choices awaiting the vet's sign-off (docs/clinical-signoff.md, Q15); the
# frontend mirrors them (frontend/src/lib/pregnancy-recheck.ts).
RECHECK_DEFAULT_DAYS = 14
RECHECK_LATEST_GESTATION_DAY = 60

# Buckets a doe may be in when a pregnancy from an off-farm or unrecorded
# service is recorded: a bought doe still in quarantine, or any doe outside
# the reproductive workflow (pregnancy, delivery and recovery buckets already
# carry a pregnancy or a litter; MALE_KIDS holds males only).
UNRECORDED_SERVICE_BUCKETS: frozenset[str] = frozenset(
    {
        Bucket.QUARANTINE.value,
        Bucket.FOUNDATION.value,
        Bucket.FEMALE_KIDS.value,
        Bucket.RESTING.value,
        Bucket.BREEDING.value,
    }
)


# ``tasks.title`` is VARCHAR(MAX_TASK_TITLE_LENGTH): a generated title that
# embeds a full husbandry checklist must stay insertable even for a
# worst-case-length tag, so the tag — never the operational content — is the
# part that gets fitted (same idea as kidding's ``_fit_tag``).
def _fit_generated_title(prefix: str, tag: str, suffix: str) -> str:
    budget = MAX_TASK_TITLE_LENGTH - len(prefix) - len(suffix)
    return f"{prefix}{tag[: max(budget, 0)]}{suffix}"


def pregnancy_bucket_for(gestation_day: int) -> str:
    """The pregnancy bucket a doe belongs in on ``gestation_day`` (breeding-01).

    The same calendar the scan path's pen-move duties walk: PREGNANCY_EARLY
    until gestation day 100 (the ration step-up), PREGNANCY_LATE until day 135
    (EKD - 15, the move to the kidding pen), DELIVERY from then on.
    """
    if gestation_day < GOAT_PROFILE.pregnancy_late_day:
        return Bucket.PREGNANCY_EARLY.value
    if gestation_day < DELIVERY_MOVE_GESTATION_DAY:
        return Bucket.PREGNANCY_LATE.value
    return Bucket.DELIVERY.value


def _latest_weight_as_of(reference_date: date) -> ColumnElement[float]:
    """Correlated SQL equivalent of ``Animal.latest_weight_kg_on``."""
    latest_recorded = (
        select(WeightRecord.weight_kg)
        .where(
            WeightRecord.animal_id == Animal.id,
            WeightRecord.date <= reference_date,
        )
        .order_by(WeightRecord.date.desc(), WeightRecord.id.desc())
        .limit(1)
        .correlate(Animal)
        .scalar_subquery()
    )
    effective_dob = func.coalesce(Animal.date_of_birth, Animal.estimated_dob)
    # The model twin falls back to the birth weight when the DOB is unknown (an unknown birth cannot
    # be in the future); SQL NULL <= date is NULL, so the unknown-DOB case needs its own branch or
    # the twins silently disagree.
    birth_weight_available = case(
        (effective_dob.is_(None), Animal.birth_weight),
        (effective_dob <= reference_date, Animal.birth_weight),
        else_=None,
    )
    return func.coalesce(latest_recorded, birth_weight_available)


# A sire who left the herd: sold, culled or dead. Statuses are terminal
# (change_status refuses a non-ACTIVE animal), and ck_animals_status_date
# guarantees each of these carries its status_date.
_DEPARTED_STATUSES = (
    AnimalStatus.SOLD.value,
    AnimalStatus.DEAD.value,
    AnimalStatus.CULLED.value,
)


def sire_in_herd_on(buck: Animal, service_date: date) -> bool:
    """Whether a sire was in the herd on a service date.

    ACTIVE, or sold, culled or dead strictly AFTER the service date: a buck
    sold on the 20th can still have his services of the 10th-14th entered
    late with their true dates, so those pregnancies reach the scan and
    kidding workflow with their real sire. The comparison is strict on
    purpose: a service dated on the day he left stays refused (the sale-day
    tests pin it, and require_status_after_recorded_facts lets a status share
    a day with the last recorded service only when that service was entered
    first). Never relax it to <=.

    A doe has no such rule: she must be ACTIVE now, because her new service
    opens a pregnancy that only a live doe can carry forward.
    """
    if buck.status == AnimalStatus.ACTIVE.value:
        return True
    return bool(
        buck.status in _DEPARTED_STATUSES
        and buck.status_date is not None
        and buck.status_date > service_date
    )


def _sire_in_herd_on_sql(reference_date: date) -> ColumnElement[bool]:
    """SQL twin of :func:`sire_in_herd_on`."""
    return or_(
        Animal.status == AnimalStatus.ACTIVE.value,
        and_(
            Animal.status.in_(_DEPARTED_STATUSES),
            Animal.status_date > reference_date,
        ),
    )


def _farm_day_end_utc(reference_date: date, timezone_name: str) -> datetime:
    """Naive-UTC instant at which the farm-local calendar day ends.

    Hold actions are stamped in naive UTC; comparing against this bound in
    SQL keeps the farm's calendar without a per-row timezone conversion.
    Corrupt timezone values fall back to the India default, like ``today``.
    """
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo(DEFAULT_BUSINESS_TIMEZONE)
    end = datetime.combine(reference_date + timedelta(days=1), time.min, tzinfo=zone)
    return end.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


def _uncleared_hold_began_after_sql(
    reference_date: date, timezone_name: str
) -> ColumnElement[bool]:
    """Whether the animal's whole uncleared hold began after ``reference_date``.

    A hold is not just its current episode. ``place_movement_restriction``
    opens a new episode (version) for every new suspicion, including one
    ticked on a death record, WITHOUT clearing the one before; only the
    clearance route appends ``CLEARED``, and it releases the hold entirely.
    So the hold has been continuous since the first episode after the last
    ``CLEARED`` version, and that whole run is judged here: every episode in
    it must have its PLACED action, and none of them may have begun on or
    before the service date. An episode begins on the farm-local day its
    PLACED action was keyed in (``acted_at``) or, when it cites a health
    event, on that event's own date (the day the suspicion was observed) if
    that is earlier, so a suspicion dated before the service still blocks it
    even if it was entered later.

    The PLACED/CLEARED pair is unique per version
    (``uq_movement_restriction_action_episode``), so counting the run's
    PLACED rows that began after the date and comparing with the run's
    length proves both at once. A run with a missing PLACED row (legacy or
    restored data) has an episode nothing dates, so it never qualifies, and
    neither does an empty run (a hold flag left on a version that was
    cleared, or never versioned): the hold fails closed.
    """
    cleared = aliased(MovementRestrictionAction, name="cleared_hold_action")
    last_cleared_version = (
        select(func.coalesce(func.max(cleared.restriction_version), 0))
        .where(
            cleared.farm_id == Animal.farm_id,
            cleared.animal_id == Animal.id,
            cleared.action == "CLEARED",
        )
        .correlate(Animal)
        .scalar_subquery()
    )
    placed = aliased(MovementRestrictionAction, name="placed_hold_action")
    placed_after_count = (
        select(func.count(placed.id))
        .select_from(placed)
        .outerjoin(
            HealthEvent,
            and_(
                HealthEvent.farm_id == placed.farm_id,
                HealthEvent.id == placed.health_event_id,
                # hfu-09: a voided suspicion keeps its restriction, but its
                # observed date was declared wrong, so the episode dates from
                # the day its PLACED action was keyed in (as a mortality
                # hold's does).
                live_health_event(),
            ),
        )
        .where(
            placed.farm_id == Animal.farm_id,
            placed.animal_id == Animal.id,
            placed.action == "PLACED",
            placed.restriction_version > last_cleared_version,
            placed.restriction_version <= Animal.restriction_version,
            placed.acted_at >= _farm_day_end_utc(reference_date, timezone_name),
            or_(HealthEvent.id.is_(None), HealthEvent.date > reference_date),
        )
        .correlate(Animal)
        .scalar_subquery()
    )
    run_length = Animal.restriction_version - last_cleared_version
    return and_(run_length >= 1, placed_after_count == run_length)


def _sire_hold_clear_sql(reference_date: date, timezone_name: str) -> ColumnElement[bool]:
    """SQL twin of the hold clause of :func:`is_buck_breeding_candidate`."""
    return or_(
        and_(
            Animal.movement_restricted.is_(False),
            Animal.suspected_scheduled_disease.is_(False),
        ),
        and_(
            Animal.status != AnimalStatus.ACTIVE.value,
            _uncleared_hold_began_after_sql(reference_date, timezone_name),
        ),
    )


async def departed_sire_hold_placed_after(
    db: AsyncSession, farm: Farm, buck: Animal, service_date: date
) -> bool:
    """Whether a departed sire's uncleared hold began after the service date.

    The hold is judged from its first uncleared episode, not just the
    current one (:func:`_uncleared_hold_began_after_sql`): a later
    suspicion, such as one ticked on his death record, does not restart it.
    Only a sire who has left the herd and still carries a hold needs the
    lookup (his PLACED/CLEARED actions, indexed by animal and version); for
    every other animal the answer is False and the current hold flags decide
    alone.
    """
    if buck.status == AnimalStatus.ACTIVE.value or not (
        buck.movement_restricted or buck.suspected_scheduled_disease
    ):
        return False
    found = (
        await db.execute(
            select(Animal.id).where(
                Animal.farm_id == farm.id,
                Animal.id == buck.id,
                _uncleared_hold_began_after_sql(service_date, farm.timezone),
            )
        )
    ).scalar_one_or_none()
    return found is not None


def _candidate_filters(
    farm_id: int,
    kind: BreedingCandidateKind,
    reference_date: date,
    timezone_name: str = DEFAULT_BUSINESS_TIMEZONE,
    *,
    exposed: Collection[int] = (),
) -> tuple[ColumnElement[bool], ...]:
    """SQL equivalent of the canonical doe/buck eligibility predicates.
    ``exposed``: the goats a shed mate's brucellosis keeps from breeding
    (services/exits.breeding_exposed)."""
    from .exits import may_breed_clause

    profile = GOAT_PROFILE
    effective_dob = func.coalesce(Animal.date_of_birth, Animal.estimated_dob)
    if kind == "herd_sire_of_record":
        # breeding-fu-01: who covered a doe whose service the farm never
        # recorded is a fact, not a mating decision. Any male of the farm in
        # the herd on the estimated service date (ACTIVE, or departed strictly
        # after it: sire_in_herd_on, which record_unrecorded_service_pregnancy
        # applies too), in any pen, with no age, weight or hold gate: an
        # onboarded buck's only weight is dated at the import, after the
        # estimate, so the mating gates would hide the real sire. A male born
        # on or after the estimate cannot be the sire (the service refuses an
        # estimate on or before his birth); one of unknown age is listed, as
        # the service accepts him.
        return (
            Animal.farm_id == farm_id,
            Animal.sex == "M",
            _sire_in_herd_on_sql(reference_date),
            or_(effective_dob.is_(None), effective_dob < reference_date),
        )
    if kind == "buck":
        age_cutoff = add_months(reference_date, -profile.min_sire_breeding_age_months)
        return (
            Animal.farm_id == farm_id,
            # quarantine-v2 round B (R44, R72; repair 5): the one exit rule: no
            # breeding bar or open case, no brucellosis or Johne's test still
            # out, no shed mate's case, and for a bought goat a negative
            # brucellosis test since the purchase.
            may_breed_clause(exposed),
            # Herd status and holds as of the service date (breeding-02); for
            # today's default this is exactly ACTIVE with no current hold,
            # because a status_date is never in the farm's future.
            _sire_in_herd_on_sql(reference_date),
            _sire_hold_clear_sql(reference_date, timezone_name),
            Animal.sex == "M",
            Animal.current_bucket.in_([Bucket.FOUNDATION.value, Bucket.BREEDING.value]),
            effective_dob.is_not(None),
            effective_dob <= age_cutoff,
            _latest_weight_as_of(reference_date) >= profile.min_sire_breeding_weight_kg,
        )

    unresolved_pregnancy = (
        select(BreedingRecord.id)
        .outerjoin(KiddingRecord, KiddingRecord.breeding_record_id == BreedingRecord.id)
        .where(
            BreedingRecord.farm_id == farm_id,
            BreedingRecord.doe_id == Animal.id,
            or_(
                BreedingRecord.outcome == BreedingOutcome.PENDING.value,
                and_(
                    BreedingRecord.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value,
                    KiddingRecord.id.is_(None),
                ),
            ),
        )
        .correlate(Animal)
        .exists()
    )
    if kind == "pregnancy_record":
        # A pregnancy is a fact, not a mating decision: no age, weight or
        # hold gate, only a live doe who carries no open service or pregnancy
        # yet, in a bucket the record can start from. A doe in quarantine must
        # belong to a purchase batch whose release is still pending, which
        # places her (and any kids she has there); one with no release coming
        # (entered straight into quarantine, or isolated there by an owner's
        # override) is moved out first (record_unrecorded_service_pregnancy).
        kidded_since_purchase = (
            select(KiddingRecord.id)
            .where(
                KiddingRecord.farm_id == farm_id,
                KiddingRecord.doe_id == Animal.id,
                KiddingRecord.date >= Animal.purchase_date,
            )
            .correlate(Animal)
            .exists()
        )
        return (
            Animal.farm_id == farm_id,
            Animal.status == AnimalStatus.ACTIVE.value,
            Animal.sex == "F",
            Animal.current_bucket.in_(sorted(UNRECORDED_SERVICE_BUCKETS)),
            or_(
                Animal.current_bucket != Bucket.QUARANTINE.value,
                and_(
                    Animal.purchase_batch_id.is_not(None),
                    pending_batch_release_clause(Animal.farm_id, Animal.purchase_batch_id),
                    ~kidded_since_purchase,
                ),
            ),
            ~unresolved_pregnancy,
        )
    age_cutoff = add_months(reference_date, -profile.min_breeding_age_months)
    return (
        Animal.farm_id == farm_id,
        Animal.status == AnimalStatus.ACTIVE.value,
        may_breed_clause(exposed),
        Animal.movement_restricted.is_(False),
        Animal.suspected_scheduled_disease.is_(False),
        Animal.sex == "F",
        Animal.current_bucket.in_(
            [*(bucket.value for bucket in BREEDING_READY_BUCKETS), Bucket.BREEDING.value]
        ),
        effective_dob.is_not(None),
        effective_dob <= age_cutoff,
        _latest_weight_as_of(reference_date) >= profile.min_breeding_weight_kg,
        ~unresolved_pregnancy,
    )


def _literal_candidate_search(q: str | None) -> ColumnElement[bool] | None:
    needle = (q or "").strip()
    if not needle:
        return None
    escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"
    return or_(
        Animal.tag_number.ilike(pattern, escape="\\"),
        Animal.name.ilike(pattern, escape="\\"),
    )


def _candidate_ids_stmt(
    farm_id: int,
    kind: BreedingCandidateKind,
    reference_date: date,
    q: str | None = None,
    timezone_name: str = DEFAULT_BUSINESS_TIMEZONE,
    *,
    exposed: Collection[int] = (),
) -> Select[tuple[int]]:
    filters = list(
        _candidate_filters(farm_id, kind, reference_date, timezone_name, exposed=exposed)
    )
    search = _literal_candidate_search(q)
    if search is not None:
        filters.append(search)
    return select(Animal.id).where(*filters)


async def breeding_candidate_page(
    db: AsyncSession,
    farm: Farm,
    kind: BreedingCandidateKind,
    *,
    q: str | None,
    limit: int,
    offset: int,
    reference_date: date | None = None,
) -> tuple[list[tuple[Animal, float | None]], int]:
    """Return one bounded eligible page and the full matching SQL count.

    The latest applicable weight is selected as one scalar per page row.
    Lifetime weight histories never cross the database boundary; unresolved
    pregnancy and all eligibility filtering remain in SQL.
    """
    when = reference_date or today(farm.timezone)
    from .exits import breeding_exposed

    exposed = await breeding_exposed(db, farm.id) if kind in ("doe", "buck") else frozenset()
    id_stmt = _candidate_ids_stmt(farm.id, kind, when, q, farm.timezone, exposed=exposed)
    total = (await db.execute(select(func.count()).select_from(id_stmt.subquery()))).scalar_one()
    filters = list(_candidate_filters(farm.id, kind, when, farm.timezone, exposed=exposed))
    search = _literal_candidate_search(q)
    if search is not None:
        filters.append(search)
    latest_weight = _latest_weight_as_of(when).label("latest_weight_kg")
    result = await db.execute(
        select(Animal, latest_weight)
        .where(*filters)
        .order_by(Animal.tag_number, Animal.id)
        .offset(offset)
        .limit(limit)
    )
    return [(animal, weight) for animal, weight in result.all()], total


async def breeding_candidate_counts(
    db: AsyncSession,
    farm: Farm,
    reference_date: date | None = None,
) -> tuple[int, int]:
    """Count eligible does and bucks in one bounded aggregate query."""
    from .exits import breeding_exposed

    when = reference_date or today(farm.timezone)
    exposed = await breeding_exposed(db, farm.id)
    doe_count = (
        select(func.count())
        .select_from(
            _candidate_ids_stmt(
                farm.id, "doe", when, timezone_name=farm.timezone, exposed=exposed
            ).subquery()
        )
        .scalar_subquery()
    )
    buck_count = (
        select(func.count())
        .select_from(
            _candidate_ids_stmt(
                farm.id, "buck", when, timezone_name=farm.timezone, exposed=exposed
            ).subquery()
        )
        .scalar_subquery()
    )
    row = (await db.execute(select(doe_count, buck_count))).one()
    return int(row[0]), int(row[1])


def is_breeding_candidate(
    doe: Animal,
    *,
    latest_weight_kg: float | None,
    has_open_breeding: bool,
    reference_date: date,
) -> bool:
    """Canonical picker and write-path predicate for a doe.

    Re-service after a failed cycle is allowed from BREEDING, but it retains
    the exact same age/weight/pregnancy requirements as first service.
    """
    profile = GOAT_PROFILE
    age = doe.age_months_on(reference_date)
    return bool(
        not has_open_breeding
        and doe.sex == "F"
        and doe.status == AnimalStatus.ACTIVE.value
        and not doe.movement_restricted
        and not doe.suspected_scheduled_disease
        and doe.current_bucket in {*BREEDING_READY_BUCKETS, Bucket.BREEDING.value}
        and age is not None
        and age >= profile.min_breeding_age_months
        and latest_weight_kg is not None
        and latest_weight_kg >= profile.min_breeding_weight_kg
    )


def is_buck_breeding_candidate(
    buck: Animal,
    *,
    latest_weight_kg: float | None,
    reference_date: date,
    hold_placed_after_reference: bool = False,
) -> bool:
    """Canonical sire predicate using a bounded latest-weight scalar.

    Age, weight and herd status are all judged on ``reference_date`` (the
    service date): a buck who left the herd strictly after it still
    qualifies (:func:`sire_in_herd_on`). A current hold blocks an ACTIVE
    buck as before. A departed buck's hold blocks only when it began on or
    before the service date; ``hold_placed_after_reference`` carries that
    fact (:func:`departed_sire_hold_placed_after`), and its default keeps the
    hold blocking.
    """
    profile = GOAT_PROFILE
    age = buck.age_months_on(reference_date)
    on_hold = bool(buck.movement_restricted or buck.suspected_scheduled_disease)
    hold_blocks = on_hold and not (
        buck.status != AnimalStatus.ACTIVE.value and hold_placed_after_reference
    )
    return bool(
        buck.sex == "M"
        and sire_in_herd_on(buck, reference_date)
        and not hold_blocks
        and buck.current_bucket in {Bucket.FOUNDATION.value, Bucket.BREEDING.value}
        and age is not None
        and age >= profile.min_sire_breeding_age_months
        and latest_weight_kg is not None
        and latest_weight_kg >= profile.min_sire_breeding_weight_kg
    )


async def breeding_weights_as_of(
    db: AsyncSession, animal_ids: list[int], reference_date: date
) -> dict[int, float | None]:
    """Return one latest applicable weight scalar for each bounded animal id."""
    rows = (
        await db.execute(
            select(Animal.id, _latest_weight_as_of(reference_date).label("latest_weight_kg"))
            .where(Animal.id.in_(animal_ids))
            .order_by(Animal.id)
        )
    ).all()
    return {animal_id: weight for animal_id, weight in rows}  # noqa: C416 — Row-typed rows need the comprehension for mypy's stubs


async def doe_has_open_breeding(db: AsyncSession, farm_id: int, doe_id: int) -> bool:
    """A PENDING, or confirmed-but-not-yet-kidded, breeding exists for the doe."""
    existing_id = (
        await db.execute(
            select(BreedingRecord.id)
            .outerjoin(KiddingRecord, KiddingRecord.breeding_record_id == BreedingRecord.id)
            .where(
                BreedingRecord.farm_id == farm_id,
                BreedingRecord.doe_id == doe_id,
                or_(
                    BreedingRecord.outcome == BreedingOutcome.PENDING.value,
                    and_(
                        BreedingRecord.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value,
                        KiddingRecord.id.is_(None),
                    ),
                ),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return existing_id is not None


async def open_pregnancy_days(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], on_date: date
) -> dict[int, int]:
    """Gestation day on ``on_date`` of each ACTIVE doe's open pregnancy (health-fu-03).

    An open pregnancy is a CONFIRMED_PREGNANT breeding record with no kidding
    (the records feeding's late_pregnancy reads), served on or before
    ``on_date``; an estimated service date (breeding-01) counts like a
    recorded one. A doe with more than one such record is read from the
    latest service. Animals that are not ACTIVE does with an open pregnancy
    are absent from the result. One statement for the whole set.
    """
    ids = sorted(set(animal_ids))
    if not ids:
        return {}
    rows = await db.execute(
        select(BreedingRecord.doe_id, func.max(BreedingRecord.breeding_date))
        .join(
            Animal,
            and_(Animal.id == BreedingRecord.doe_id, Animal.farm_id == BreedingRecord.farm_id),
        )
        .outerjoin(KiddingRecord, KiddingRecord.breeding_record_id == BreedingRecord.id)
        .where(
            BreedingRecord.farm_id == farm_id,
            BreedingRecord.doe_id.in_(ids),
            BreedingRecord.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value,
            BreedingRecord.breeding_date <= on_date,
            KiddingRecord.id.is_(None),
            Animal.status == AnimalStatus.ACTIVE.value,
            Animal.sex == "F",
        )
        .group_by(BreedingRecord.doe_id)
    )
    return {doe_id: (on_date - served).days for doe_id, served in rows.all()}


async def gestation_days_on(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], on_date: date
) -> dict[int, int]:
    """Each doe's gestation day on ``on_date`` by the records as they stand
    now, a pregnancy that ended after that day included (quarantine-v2 round B,
    repair 5: what a past drench had to leave out is judged on its own day)."""
    ids = sorted(set(animal_ids))
    if not ids:
        return {}
    rows = await db.execute(
        select(BreedingRecord.doe_id, func.max(BreedingRecord.breeding_date))
        .outerjoin(KiddingRecord, KiddingRecord.breeding_record_id == BreedingRecord.id)
        .where(
            BreedingRecord.farm_id == farm_id,
            BreedingRecord.doe_id.in_(ids),
            BreedingRecord.outcome.in_(
                [BreedingOutcome.CONFIRMED_PREGNANT.value, BreedingOutcome.ABORTED.value]
            ),
            BreedingRecord.breeding_date <= on_date,
            or_(KiddingRecord.id.is_(None), KiddingRecord.date > on_date),
            or_(BreedingRecord.loss_date.is_(None), BreedingRecord.loss_date > on_date),
        )
        .group_by(BreedingRecord.doe_id)
    )
    return {int(doe_id): (on_date - served).days for doe_id, served in rows.all()}


async def arrival_late_pregnant_looks(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int]
) -> dict[int, LatePregnantLook]:
    """The females the vet marked visibly late pregnant on their live arrival
    check, each with the evidence that ended the look (quarantine-v2 round B,
    repairs 4 and 5: services/quarantine_pregnancy.judged_look). The dosing
    rules use the later of the look and her recorded day: levamisole and the
    tick-fever drugs (services/medicines), PPR (vaccine_deferrals), the
    whole-body tick treatment (services/tick_checks)."""
    from .quarantine_pregnancy import late_pregnant_looks

    return await late_pregnant_looks(db, farm_id, animal_ids)


async def _latest_kidding_date(db: AsyncSession, farm_id: int, doe_id: int) -> date | None:
    """The doe's most recent calving/kidding date (for the voluntary waiting period)."""
    return (
        await db.execute(
            select(func.max(KiddingRecord.date)).where(
                KiddingRecord.farm_id == farm_id, KiddingRecord.doe_id == doe_id
            )
        )
    ).scalar_one_or_none()


async def _buck_open_service_count(db: AsyncSession, farm_id: int, buck_id: int) -> int:
    """Open services currently assigned to a sire (PENDING or confirmed-undelivered).

    The SPEC's 1-buck-per-20-does mating policy is enforced on this counter:
    a sire whose open services already equal ``BUCK_DOE_RATIO`` is over-used,
    concentrating genetics and overworking the buck. The count is bounded by
    the ratio check itself, so it stays a cheap aggregate. Only services
    observed on the farm count (``herd_recorded_service_clause``).
    """
    count = (
        await db.execute(
            select(func.count())
            .select_from(BreedingRecord)
            .outerjoin(KiddingRecord, KiddingRecord.breeding_record_id == BreedingRecord.id)
            .where(
                BreedingRecord.farm_id == farm_id,
                BreedingRecord.buck_id == buck_id,
                # An owner-recorded pregnancy by a herd buck from an estimated
                # date (breeding-01, onboarding) is a service from the past,
                # not current work for the buck.
                herd_recorded_service_clause(),
                or_(
                    BreedingRecord.outcome == BreedingOutcome.PENDING.value,
                    and_(
                        BreedingRecord.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value,
                        KiddingRecord.id.is_(None),
                    ),
                ),
            )
        )
    ).scalar_one()
    return int(count)


async def _latest_doe_reproductive_boundary(
    db: AsyncSession, farm_id: int, doe_id: int, *, except_record_id: int | None = None
) -> date | None:
    """Latest factual boundary after which a new service may be recorded.

    The normal breeding endpoint is an operational append-only workflow, not
    a historical insertion API.  A completed failed cycle ends at its actual
    ultrasound result, a lost pregnancy at its loss date, and a delivered
    pregnancy at the kidding date.  Reading all maxima in one statement keeps
    the check constant-query even for a doe with a long reproductive history.

    A pregnancy only an estimate recorded, since found never to have been
    (UNASSESSED: services/quarantine_pregnancy), is no such event;
    ``except_record_id``: the record whose own date is being judged.

    The caller holds the doe row lock. Ultrasound, loss, and kidding writes
    take that same lock first, so no concurrent terminal fact can appear
    between this snapshot and the new breeding insert.
    """
    breeding_facts = (
        select(
            func.max(BreedingRecord.breeding_date).label("latest_breeding_date"),
            func.max(BreedingRecord.ultrasound_result_date).label("latest_ultrasound_result_date"),
            func.max(BreedingRecord.loss_date).label("latest_loss_date"),
        )
        .where(
            BreedingRecord.farm_id == farm_id,
            BreedingRecord.doe_id == doe_id,
            BreedingRecord.id != (except_record_id or 0),
            ~and_(
                BreedingRecord.service_date_estimated.is_(True),
                BreedingRecord.outcome == BreedingOutcome.UNASSESSED.value,
            ),
        )
        .subquery()
    )
    latest_kidding = (
        select(func.max(KiddingRecord.date))
        .where(KiddingRecord.farm_id == farm_id, KiddingRecord.doe_id == doe_id)
        .scalar_subquery()
    )
    row = (
        await db.execute(
            select(
                breeding_facts.c.latest_breeding_date,
                breeding_facts.c.latest_ultrasound_result_date,
                breeding_facts.c.latest_loss_date,
                latest_kidding.label("latest_kidding_date"),
            )
        )
    ).one()
    facts = [value for value in row if value is not None]
    return max(facts) if facts else None


async def derived_heat_cycle_number(db: AsyncSession, farm_id: int, doe_id: int) -> int:
    """Cycle index of the doe's next service, derived from her own history.

    A re-service belongs to cycle N+1 only while the preceding cycles FAILED;
    a confirmed pregnancy (kidded or lost) ends the run and the next service
    starts a fresh cycle 1. Client input is not trusted here — no client ever
    sent the field, so every stored record claimed cycle 1 and the reports'
    first-cycle metric degenerated into the overall conception rate. The scan
    is bounded by the column's own 1..99 CHECK.
    """
    outcomes = list(
        (
            await db.execute(
                select(BreedingRecord.outcome)
                .where(
                    BreedingRecord.farm_id == farm_id,
                    BreedingRecord.doe_id == doe_id,
                    BreedingRecord.outcome != BreedingOutcome.PENDING.value,
                )
                .order_by(BreedingRecord.breeding_date.desc(), BreedingRecord.id.desc())
                .limit(MAX_HEAT_CYCLE_NUMBER - 1)
            )
        ).scalars()
    )
    failed_streak = 0
    for outcome in outcomes:
        if outcome != BreedingOutcome.FAILED.value:
            break
        failed_streak += 1
    return min(failed_streak + 1, MAX_HEAT_CYCLE_NUMBER)


async def _grandparent_ids(db: AsyncSession, farm_id: int, parent_ids: set[int]) -> set[int]:
    """Grandparent ids of an animal via its parents' sire_id/dam_id columns.

    Bounded to the (at most two) parent rows; an empty parent set
    short-circuits so animals of unknown ancestry cost no query.
    """
    if not parent_ids:
        return set()
    rows = await db.execute(
        select(Animal.sire_id, Animal.dam_id).where(
            Animal.farm_id == farm_id,
            Animal.id.in_(parent_ids),
        )
    )
    return {
        ancestor_id
        for sire_id, dam_id in rows.all()
        for ancestor_id in (sire_id, dam_id)
        if ancestor_id is not None
    }


async def create_breeding_record(
    db: AsyncSession,
    farm: Farm,
    doe: Animal,
    buck: Animal | None,
    breeding_date: date,
    created_by_id: int | None = None,
    *,
    doe_latest_weight_kg: float | None,
    has_open_breeding: bool,
    method: str = BreedingMethod.NATURAL.value,
    semen_sire_name: str | None = None,
    actor_is_owner: bool = False,
    already_happened: bool = False,
) -> BreedingRecord:
    """Record a natural service (see the module's create route).

    ``already_happened`` (quarantine-v2 round B, repair 5; the owner's only): a
    mating nobody chose, by a goat the picker would not offer (a fattening male
    through the fence). It is a fact the drug, vaccine and kidding rules need,
    so the mating policy (kin, the 1:20 cap, her age and weight) does not refuse
    it; the dates' own rules do, and no bar changes."""
    participants: list[tuple[Animal, str]] = [(doe, "Doe")]
    profile = GOAT_PROFILE
    if method != BreedingMethod.NATURAL.value:
        # The goat (meat) protocol is natural cover with buck rotation; an
        # AI/AI_SEXED claim both bypasses the buck:doe ratio cap (the
        # genetic-concentration control) and erases sire lineage — kids from
        # such a pregnancy record sire_id=None.
        raise ValueError(
            "AI and sexed-semen services are not part of the goat protocol — "
            "record a NATURAL service with a herd buck"
        )
    if buck is None:
        raise ValueError("A natural service requires a herd buck")
    participants.append((buck, "Buck"))
    # The raise above guarantees NATURAL (and the buck), so the old
    # method-conditional and buck-None branches were dead code.
    # Inbreeding fence (buck rotation promise): parent-offspring,
    # full-sibling, grandparent-grandchild and avuncular
    # (sibling-of-parent) pairings corrupt the lineage graph that kidding
    # writes (sire_id/dam_id) and every downstream retention decision
    # inherits. Half-sibling pairings remain permitted, matching common
    # livestock practice. Ancestry walks exactly two generations over the
    # sire_id/dam_id columns the fence itself maintains.
    doe_parent_ids = {p for p in (doe.sire_id, doe.dam_id) if p is not None}
    buck_parent_ids = {p for p in (buck.sire_id, buck.dam_id) if p is not None}
    buck_is_doe_parent = buck.id in doe_parent_ids
    doe_is_buck_parent = doe.id in buck_parent_ids
    full_siblings = (
        doe.sire_id is not None
        and doe.sire_id == buck.sire_id
        and doe.dam_id is not None
        and doe.dam_id == buck.dam_id
    )
    doe_grandparents = await _grandparent_ids(db, farm.id, doe_parent_ids)
    buck_grandparents = await _grandparent_ids(db, farm.id, buck_parent_ids)
    # A parent of one partner being a grandparent of the other is exactly
    # an uncle-niece (avuncular) pairing, in either direction.
    avuncular = bool((buck_parent_ids & doe_grandparents) or (doe_parent_ids & buck_grandparents))
    if not already_happened and (
        buck_is_doe_parent
        or doe_is_buck_parent
        or full_siblings
        or buck.id in doe_grandparents
        or doe.id in buck_grandparents
        or avuncular
    ):
        raise ValueError(
            f"{buck.tag_number} and {doe.tag_number} are close kin "
            "(parent-offspring, full siblings, grandparent-grandchild "
            "or avunculate) — the mating policy rejects inbreeding; "
            "use another sire"
        )
    for animal, role in participants:
        if animal.effective_dob and breeding_date < animal.effective_dob:
            raise BreedingChronologyError(
                f"{role} breeding chronology cannot predate its recorded birth date"
            )
        if animal.purchase_date and breeding_date < animal.purchase_date:
            raise BreedingChronologyError(
                f"{role} breeding chronology cannot predate its recorded purchase date"
            )
    if has_open_breeding:
        raise ValueError(f"{doe.tag_number} already has an unresolved breeding/pregnancy")
    if doe.cull_candidate and not actor_is_owner:
        # The flag fired after the species' failed-service limit; serving her
        # again is an explicit owner decision (conceiving clears the flag).
        raise ValueError(
            f"{doe.tag_number} is flagged as a cull candidate after "
            f"{profile.failed_services_before_cull} failed services — only the "
            "farm owner can record another service for her"
        )
    cull_rule_overridden = doe.cull_candidate and actor_is_owner
    latest_boundary = await _latest_doe_reproductive_boundary(db, farm.id, doe.id)
    if latest_boundary is not None and breeding_date <= latest_boundary:
        raise ValueError(
            f"Breeding date must be after {doe.tag_number}'s latest reproductive "
            f"event on {latest_boundary.isoformat()}"
        )
    # Voluntary waiting period: a service dated before the last kidding plus
    # the VWP is biologically invalid. The floor mirrors the postpartum
    # recovery window and the bucket graph already keeps surviving-litter
    # does in RECOVERY (not breeding-ready) until weaning.
    latest_calving = await _latest_kidding_date(db, farm.id, doe.id)
    if latest_calving is not None:
        vwp_floor = latest_calving + timedelta(days=profile.voluntary_waiting_days)
        if breeding_date < vwp_floor:
            raise ValueError(
                f"{doe.tag_number} is inside the {profile.voluntary_waiting_days}-day "
                f"voluntary waiting period after her {profile.parturition} on "
                f"{latest_calving.isoformat()} — earliest service date is "
                f"{vwp_floor.isoformat()}"
            )
    if buck is not None and not already_happened:
        open_services = await _buck_open_service_count(db, farm.id, buck.id)
        if open_services >= BUCK_DOE_RATIO:
            raise ValueError(
                f"{buck.tag_number} already covers {open_services} open services — "
                f"the mating policy caps a buck at {BUCK_DOE_RATIO} does "
                "(1:20 buck:doe ratio); use another sire"
            )
    # Deliberately no ordering check against bucket moves: moves are always
    # stamped with the day they were *recorded* (MoveIn carries no date), so a
    # breeding that physically happened before a same-day move legitimately
    # predates it. Rejecting that ordering made every backdated breeding —
    # which the schema explicitly supports — unrecordable after any move.
    ultrasound_date = planned_ultrasound_date(breeding_date)
    br = BreedingRecord(
        farm_id=farm.id,
        doe_id=doe.id,
        buck_id=buck.id if buck is not None else None,
        semen_sire_name=(semen_sire_name or "").strip() or None
        if method != BreedingMethod.NATURAL.value
        else None,
        breeding_date=breeding_date,
        method=method,
        heat_cycle_number=await derived_heat_cycle_number(db, farm.id, doe.id),
        ultrasound_date=ultrasound_date,
        outcome=BreedingOutcome.PENDING.value,
        created_by_id=created_by_id,
    )
    db.add(br)
    if cull_rule_overridden:
        # Logged only once every later validation has passed: an unbounded
        # service streak on a 3×-failed dam must leave an auditable trail of
        # who allowed it — and never claim an override for a request that
        # was subsequently refused by chronology, VWP or the ratio cap.
        logger.warning(
            "Cull-rule override: user %s recorded another service for cull-candidate "
            "doe %s (farm %s) beyond the %s-failed-services limit",
            created_by_id,
            doe.tag_number,
            farm.id,
            profile.failed_services_before_cull,
        )
    await db.flush()
    await _add_task(
        db,
        farm.id,
        f"Pregnancy check: {doe.tag_number} (bred {breeding_date.strftime('%d-%m')})",
        ultrasound_date,
        TaskCategory.ULTRASOUND,
        animal_id=doe.id,
        breeding_record_id=br.id,
        title_key="pregnancy_check",
        title_args={
            "tag": doe.tag_number,
            "breeding_date": breeding_date.isoformat(),
            "due_date": ultrasound_date.isoformat(),
        },
    )
    # The return-to-heat window is the first chance to catch a failed service
    # (~21-day oestrous cycle: a doe standing heat again 18–21 days after
    # breeding proves the service did not hold). Watching it beats waiting for
    # the +32-day scan, and either ultrasound outcome closes this duty.
    await _add_task(
        db,
        farm.id,
        _fit_generated_title(
            "Return-to-heat watch: ",
            doe.tag_number,
            " — days 18–21 post-service; a standing heat means the service "
            "failed; record the observation early",
        ),
        breeding_date + timedelta(days=EARLIEST_RETURN_TO_HEAT_DAYS),
        TaskCategory.HEAT_WATCH,
        animal_id=doe.id,
        breeding_record_id=br.id,
        title_key="return_to_heat_watch",
        title_args={
            "tag": doe.tag_number,
            "due_date": (breeding_date + timedelta(days=EARLIEST_RETURN_TO_HEAT_DAYS)).isoformat(),
        },
    )
    # This service answers the doe's re-breeding prompt — the REBREED duty's
    # purpose is exactly this record. Complete it now (attributed to the
    # recorder, like the ultrasound duty on a confirmed pregnancy) instead of
    # letting it linger overdue through her next pregnancy.
    for task in await _pending_tasks_for(
        db, farm.id, for_update=True, animal_id=doe.id, category=TaskCategory.REBREED.value
    ):
        if task.status == TaskStatus.PENDING.value:
            task.status = TaskStatus.DONE.value
            task.completed_by_id = created_by_id
            task.completed_at = utcnow()
            _clear_task_rejection(task)
    # The flush-window guard needs the doe's RESTING residency date; sessions
    # run autoflush=False and the request path does not load bucket_moves.
    resting_since: date | None = None
    if doe.current_bucket == Bucket.RESTING.value:
        resting_since = await db.scalar(
            select(func.max(BucketMove.effective_date)).where(
                BucketMove.farm_id == farm.id,
                BucketMove.animal_id == doe.id,
                BucketMove.to_bucket == Bucket.RESTING.value,
            )
        )
    if doe.current_bucket != Bucket.QUARANTINE.value:
        # A doe mated by accident in the shed stays there: her batch's release
        # places her.
        move_animal(
            db,
            doe,
            Bucket.BREEDING.value,
            "Bred",
            created_by_id=created_by_id,
            context="history_override" if already_happened else "breeding",
            reference_date=breeding_date,
            resting_since=resting_since,
            facts=(doe_latest_weight_kg, False),
        )
    await db.flush()
    return br


async def _add_pen_move_duty(
    db: AsyncSession,
    br: BreedingRecord,
    doe: Animal,
    ekd: date,
    *,
    to_late: bool,
    not_before: date | None = None,
) -> None:
    """One pregnancy pen-move duty: the gestation-day-100 ration step-up
    (PREGNANCY_LATE, EKD - 50) or the move to the kidding pen (DELIVERY,
    EKD - 15), on its exact calendar date (``not_before``: a pregnancy whose
    date was corrected to a later stage is moved from that day on;
    services/tasks.complete_task reads the duty by its key)."""
    if to_late:
        # Ration step-up at gestation day 100 (EKD - 50): the EARLY->LATE pen
        # move the seeded bucket definitions promise. Kept breeding-linked so
        # the kidding-time sweep (and mark_aborted) cancels it if the doe
        # delivers or the pregnancy is lost first.
        due = ekd - timedelta(days=PREGNANCY_LATE_MOVE_DAYS_BEFORE_EKD)
        due = max(due, not_before) if not_before is not None else due
        await _add_task(
            db,
            br.farm_id,
            f"Move {doe.tag_number} to PREGNANCY_LATE (gestation day 100 — ration step-up)",
            due,
            TaskCategory.BUCKET_MOVE,
            animal_id=doe.id,
            breeding_record_id=br.id,
            title_key="move_to_pregnancy_late",
            title_args={"tag": doe.tag_number, "due_date": due.isoformat()},
        )
        return
    due = ekd - timedelta(days=GOAT_PROFILE.prepartum_move_lead_days)
    due = max(due, not_before) if not_before is not None else due
    await _add_task(
        db,
        br.farm_id,
        f"Move {doe.tag_number} to DELIVERY (kidding in ~2 weeks)",
        due,
        TaskCategory.BUCKET_MOVE,
        animal_id=doe.id,
        breeding_record_id=br.id,
        title_key="move_to_delivery",
        title_args={
            "tag": doe.tag_number,
            "kidding_date": ekd.isoformat(),
            "due_date": due.isoformat(),
        },
    )


# health-fu-03: the pre-kidding ET + TT duty and its booster, by title key
# (a row stored before title keys renders no ET clause, so it is not kept
# current), and the title_args keys of their ET clause.
PRE_KIDDING_TITLE_KEYS: tuple[str, ...] = ("pre_kidding_vaccine", PRE_KIDDING_BOOSTER_TITLE_KEY)
PRE_KIDDING_ET_CLAUSE_KEYS: tuple[str, ...] = ("batch_et_due", "recent_et_dose")


async def et_doses_near(
    db: AsyncSession,
    farm_id: int,
    animal_ids: Sequence[int],
    on: date,
    *,
    course_booster_due: date | None = None,
    include_seller: bool = True,
) -> dict[int, date]:
    """health-fu-03: each of these animals with an ET-giving dose within
    ET_REPEAT_WINDOW_DAYS of ``on``, before or after it, and that dose (the
    nearest; the earlier on a tie). One statement. What the record route's
    ET-repeat guard refuses (api/health.py ET_REPEAT_DETAIL), and what the
    pre-kidding duties' ``recent_et_dose`` clause names before anyone doses.

    ``course_booster_due``: the record closes a pre-kidding ET + TT booster
    duty due that day (is_pre_kidding_booster_duty), the second dose of her
    course, scheduled PRE_KIDDING_BOOSTER_GAP_DAYS after the first dose's due
    date. Its date never moves, and a linked first dose is never early, so a
    first dose given even a day late would leave the booster within the
    window. An animal is not listed when her course so far holds ONE ET dose,
    dated ET_COURSE_BOOSTER_MIN_GAP_DAYS or more before ``on``: the first dose
    given late, or the batch or herd ET dose given in its place. The course
    runs from ET_REPEAT_WINDOW_DAYS before the first dose's due date (a
    stand-in dose can come that much before it, as the duty's batch_et_due
    clause reads the overlap) through the window after ``on``. A closer dose,
    a dose after ``on``, or a second earlier one (this booster would be her
    third ET dose) still lists her.
    """
    window = timedelta(days=ET_REPEAT_WINDOW_DAYS)
    start = on - window
    if course_booster_due is not None:
        start = min(
            start,
            course_booster_due - timedelta(days=PRE_KIDDING_BOOSTER_GAP_DAYS) - window,
        )
    doses = await et_dose_dates(
        db,
        farm_id=farm_id,
        animal_ids=animal_ids,
        start=start,
        end=on + window,
        include_seller=include_seller,
    )
    found: dict[int, date] = {}
    for animal_id, days in doses.items():
        near = [day for day in days if abs((day - on).days) <= ET_REPEAT_WINDOW_DAYS]
        if not near:
            continue
        if (
            course_booster_due is not None
            and len(days) == 1
            and (on - days[0]).days >= ET_COURSE_BOOSTER_MIN_GAP_DAYS
        ):
            continue
        found[animal_id] = min(near, key=lambda day: (abs((day - on).days), day))
    return found


async def _pre_kidding_et_overlap(
    db: AsyncSession,
    doe: Animal,
    duties: Sequence[tuple[date, bool]],
    *,
    as_of: date | None,
) -> list[dict[str, str]]:
    """The ET clause of each pre-kidding ET + TT duty (due date, is it the
    booster), in the given order (health-fu-03).

    A pregnant arrival's pre-kidding dose can fall within days of her batch's
    ET + TT steps (quarantine-v2: dose 1 on day 4, the booster on day 25, and
    their catch-ups), and a herd ET round (the May ET round, a monthly ET
    booster and repeat round) can come days before it, and nothing linked
    them, so the crew gave both. Each duty's ``title_args`` carry one of these (the
    clients render the clause, taskGen.pre_kidding_vaccine_batch_et /
    _recent_et), read for the day the duty can next be given: its due date,
    or ``as_of`` when it is overdue.

    - ``recent_et_dose``: the ET-giving dose (dose_gives_et: the batch
      duty's, a herd round's, a pre-kidding one) the record route would
      refuse this duty's dose for (et_doses_near, with the booster's course
      rule): the vet decides whether to give this one.
    - ``batch_et_due``: otherwise, she is in her purchase batch's quarantine,
      and a PENDING batch step giving ET that will dose her (quarantine-v2
      round A, repair 1, INV8: it lists her and the one deferral rule does not
      defer her, both on the step's own dose day;
      quarantine_steps.steps_listing) is due within ET_REPEAT_WINDOW_DAYS of
      that day, either side. An overdue batch step counts from ``as_of``, the
      earliest day it can still be given. Give one dose.

    Written when the duties are scheduled, and again whenever an ET-giving
    dose is recorded for her (refresh_pre_kidding_et_clauses, from the record
    route), so the board names a dose recorded after the duty was created,
    and a batch dose already given no longer reads "give one dose". The
    English titles keep their text.
    """
    if not duties:
        return []
    window = timedelta(days=ET_REPEAT_WINDOW_DAYS)

    def next_day(due: date) -> date:
        return max(due, as_of) if as_of is not None else due

    batch_et_dues: list[date] = []
    if doe.current_bucket == Bucket.QUARANTINE.value and doe.purchase_batch_id is not None:
        from .quarantine_steps import steps_listing

        farm = await db.get(Farm, doe.farm_id)
        business_day = today(farm.timezone if farm is not None else "Asia/Kolkata")
        batch_et_dues = [
            step.due_date
            for step in await steps_listing(
                db, doe, today=as_of or business_day, programme=ET_TEMPLATE
            )
        ]
    clauses: list[dict[str, str]] = []
    for due, booster in duties:
        day = next_day(due)
        recent = (
            await et_doses_near(
                db,
                doe.farm_id,
                [doe.id],
                day,
                course_booster_due=due if booster else None,
            )
        ).get(doe.id)
        if recent is not None:
            clauses.append({"recent_et_dose": recent.isoformat()})
            continue
        overlapping = [
            batch_due for batch_due in batch_et_dues if abs(next_day(batch_due) - day) <= window
        ]
        clauses.append({"batch_et_due": overlapping[0].isoformat()} if overlapping else {})
    return clauses


async def pending_pre_kidding_task_ids(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int]
) -> list[int]:
    """health-fu-03: the PENDING pre-kidding ET + TT duties (and boosters) of
    these animals, by title key, in ascending id: the record route locks them
    with its other tasks, after the animals, before an ET-giving dose
    refreshes their clause (refresh_pre_kidding_et_clauses)."""
    ids = sorted(set(animal_ids))
    if not ids:
        return []
    return list(
        (
            await db.execute(
                select(Task.id)
                .where(
                    Task.farm_id == farm_id,
                    Task.animal_id.in_(ids),
                    Task.status == TaskStatus.PENDING.value,
                    Task.category == TaskCategory.VACCINE.value,
                    Task.title_key.in_(PRE_KIDDING_TITLE_KEYS),
                )
                .order_by(Task.id)
            )
        ).scalars()
    )


async def refresh_pre_kidding_et_clauses(
    db: AsyncSession, tasks: Sequence[Task], *, on: date
) -> None:
    """health-fu-03: rewrite the ET clause of these pre-kidding ET + TT duties
    (locked by the caller) from the current doses and batch duties, as of the
    farm's business day ``on`` (_pre_kidding_et_overlap). The record route
    calls it after an ET-giving dose is recorded for their does: a herd
    round's ET, the batch's ET + Tetanus, a pre-kidding dose. A duty no longer
    PENDING, or not a pre-kidding duty, is left alone. title_args is
    reassigned, never mutated in place, so the change is flushed.

    hfu-09: the void calls this for the does whose voided record gave ET,
    and closes ET vet checks naming a voided dose (services/health_void).
    """
    by_doe: dict[int, list[Task]] = {}
    for task in tasks:
        if (
            task.status != TaskStatus.PENDING.value
            or task.category != TaskCategory.VACCINE.value
            or task.title_key not in PRE_KIDDING_TITLE_KEYS
            or task.animal_id is None
        ):
            continue
        by_doe.setdefault(task.animal_id, []).append(task)
    for doe_id, doe_tasks in sorted(by_doe.items()):
        doe = await db.get(Animal, doe_id)
        if doe is None:
            continue
        clauses = await _pre_kidding_et_overlap(
            db,
            doe,
            [
                (task.due_date, task.title_key == PRE_KIDDING_BOOSTER_TITLE_KEY)
                for task in doe_tasks
            ],
            as_of=on,
        )
        for task, clause in zip(doe_tasks, clauses, strict=True):
            kept = {
                key: value
                for key, value in (task.title_args or {}).items()
                if key not in PRE_KIDDING_ET_CLAUSE_KEYS
            }
            refreshed = {**kept, **clause}
            if refreshed != task.title_args:
                task.title_args = refreshed


# health-fu-03: the vet's check of an ET dose given within
# ET_REPEAT_WINDOW_DAYS of another without the vet's order, recorded as
# already given (HealthEventIn.et_repeat_already_given). A HEALTH_CHECK duty
# routes to the farm's VET preset role.
ET_REPEAT_VET_CHECK_TITLE_KEY = "et_repeat_vet_check"


async def add_et_repeat_vet_check(
    db: AsyncSession,
    farm_id: int,
    animal: Animal,
    *,
    dose_day: date,
    other_day: date,
    due: date,
) -> Task:
    """health-fu-03: flag for the vet an ET dose recorded as already given
    within ET_REPEAT_WINDOW_DAYS of another ET dose: one HEALTH_CHECK duty
    for the animal, due ``due`` (the farm's business day), naming both dose
    dates. The crew records the truth, and the vet decides what follows (the
    pre-kidding booster, an adverse-reaction watch)."""
    return await _add_task(
        db,
        farm_id,
        (
            f"Vet check: {animal.tag_number} had an ET dose on {dose_day.isoformat()} "
            f"not ordered by the vet, within {ET_REPEAT_WINDOW_DAYS} days of the ET dose "
            f"on {other_day.isoformat()}"
        )[:MAX_TASK_TITLE_LENGTH],
        due,
        TaskCategory.HEALTH_CHECK,
        animal_id=animal.id,
        title_key=ET_REPEAT_VET_CHECK_TITLE_KEY,
        title_args={
            "tag": animal.tag_number,
            "dose_date": dose_day.isoformat(),
            "other_date": other_day.isoformat(),
        },
    )


async def _schedule_pregnancy_duties(
    db: AsyncSession,
    br: BreedingRecord,
    doe: Animal,
    ekd: date,
    *,
    as_of: date | None = None,
    defer_pen_moves: bool = False,
    given: Sequence[date] = (),
) -> None:
    """The pre-kidding duty set of a confirmed pregnancy.

    Vaccines (ET+TT and its booster), the DELIVERY move, the day-100
    PREGNANCY_LATE move, the birthing-kit check, a daily kidding watch over
    the last week and the kidding due date.

    The scan path (``as_of`` None) dates every duty on its calendar day and
    creates them in exactly this order (pinned by
    test_mutation38_livestock_pregnancy_duty_calendar).

    A pregnancy recorded late from an off-farm or unrecorded service
    (breeding-01) passes ``as_of``, the day it is recorded, and nothing is
    dated before it: the first ET+TT dose and the kit check move up to
    ``as_of``; the booster still follows the first dose by
    PRE_KIDDING_BOOSTER_GAP_DAYS and is dropped when that leaves it within
    PRE_KIDDING_BOOSTER_MIN_LEAD_DAYS of the expected kidding; only the watch
    days still ahead are created; and a pen move is created only while it is
    still ahead (a doe already past it is placed in its bucket directly).
    ``defer_pen_moves`` (a doe in quarantine) creates no pen move at all: the
    quarantine release places her and schedules the ones then still ahead
    (schedule_remaining_pregnancy_moves). The kidding due date is never
    moved: an overdue one is the honest signal that she is past her date.

    ``given`` (quarantine-v2 round B, repair 5: a pregnancy whose date
    changed): the days of her pre-kidding doses already given inside the new
    date's window. Two leave nothing to give; one leaves the booster only,
    spaced from it.
    """
    profile = GOAT_PROFILE
    vaccine_due = ekd - timedelta(days=PRE_KIDDING_VACCINE_LEAD_DAYS)
    calendar_booster_due = ekd - timedelta(days=PRE_KIDDING_BOOSTER_LEAD_DAYS)
    booster_due: date | None = calendar_booster_due
    kit_due = ekd - timedelta(days=profile.birthing_kit_lead_days)
    if as_of is not None:
        vaccine_due = max(vaccine_due, as_of)
        spaced_booster_due = max(
            calendar_booster_due, vaccine_due + timedelta(days=PRE_KIDDING_BOOSTER_GAP_DAYS)
        )
        booster_due = (
            None
            if spaced_booster_due > ekd - timedelta(days=PRE_KIDDING_BOOSTER_MIN_LEAD_DAYS)
            else spaced_booster_due
        )
        kit_due = max(kit_due, as_of)
        if given:
            spaced = max(
                calendar_booster_due,
                as_of,
                max(given) + timedelta(days=PRE_KIDDING_BOOSTER_GAP_DAYS),
            )
            last = ekd - timedelta(days=PRE_KIDDING_BOOSTER_MIN_LEAD_DAYS)
            booster_due = spaced if len(given) == 1 and spaced <= last else None
    first_dose = not given
    et_overlap = await _pre_kidding_et_overlap(
        db,
        doe,
        ([(vaccine_due, False)] if first_dose else [])
        + ([] if booster_due is None else [(booster_due, True)]),
        as_of=as_of,
    )
    if first_dose:
        await _add_task(
            db,
            br.farm_id,
            f"{PRE_KIDDING_VACCINE_TITLE}: {doe.tag_number}",
            vaccine_due,
            TaskCategory.VACCINE,
            animal_id=doe.id,
            breeding_record_id=br.id,
            title_key="pre_kidding_vaccine",
            title_args={
                "tag": doe.tag_number,
                "due_date": vaccine_due.isoformat(),
                **et_overlap[0],
            },
        )
    # The seeded ET+TT template promises two doses 15 days apart;
    # the booster closes that gap (primary + booster pre-kidding).
    if booster_due is not None:
        await _add_task(
            db,
            br.farm_id,
            f"{PRE_KIDDING_VACCINE_TITLE} booster: {doe.tag_number}",
            booster_due,
            TaskCategory.VACCINE,
            animal_id=doe.id,
            breeding_record_id=br.id,
            title_key=PRE_KIDDING_BOOSTER_TITLE_KEY,
            title_args={
                "tag": doe.tag_number,
                "due_date": booster_due.isoformat(),
                **et_overlap[-1],
            },
        )
    if not defer_pen_moves:
        delivery_move_due = ekd - timedelta(days=profile.prepartum_move_lead_days)
        late_move_due = ekd - timedelta(days=PREGNANCY_LATE_MOVE_DAYS_BEFORE_EKD)
        if as_of is None or delivery_move_due > as_of:
            await _add_pen_move_duty(db, br, doe, ekd, to_late=False)
        if as_of is None or late_move_due > as_of:
            await _add_pen_move_duty(db, br, doe, ekd, to_late=True)
    # The birthing kit must exist before the first kid does. The checklist
    # is the duty's operational content, so the tag is the fitted part (see
    # _fit_generated_title) and the due date is the compact farm-facing
    # date the task board already sorts on.
    await _add_task(
        db,
        br.farm_id,
        _fit_generated_title(
            "Birthing kit check: ",
            doe.tag_number,
            f" due {ekd.strftime('%d-%m')} — 7% iodine+cup, towels, disinfected "
            "scissors, lubricant, gloves, lamp, thermometer, tube+syringe, "
            "colostrum+electrolytes, weigh sling, ear tags+applicator",
        ),
        kit_due,
        TaskCategory.BIRTHING_KIT,
        animal_id=doe.id,
        breeding_record_id=br.id,
        title_key="birthing_kit_check",
        title_args={
            "tag": doe.tag_number,
            "kidding_date": ekd.isoformat(),
            "due_date": kit_due.isoformat(),
        },
    )
    # One watch duty per day across the final week: the kidding window
    # opens at 145 days (EKD − 5), and the signs (udder fill, tail-head
    # ligaments, vulva discharge) are only meaningful as a daily look.
    # The due-day duty additionally carries the dystocia escalation rule
    # (assist after 30 min of straining without progress; vet if not
    # corrected in 15–20 min) — the one day labor can actually start.
    for watch_offset in range(profile.kidding_watch_start_days, -1, -1):
        watch_due = ekd - timedelta(days=watch_offset)
        if as_of is not None and watch_due < as_of:
            continue
        if watch_offset == 0:
            watch_suffix = (
                f" (due {ekd.strftime('%d-%m')}) — labor watch through the night; "
                "assist after 30 min straining w/o progress; "
                "call vet if 15–20 min unresolved"
            )
        else:
            watch_suffix = (
                f" (due {ekd.strftime('%d-%m')}) — check udder fill, tail-head "
                "ligaments, vulva discharge"
            )
        await _add_task(
            db,
            br.farm_id,
            _fit_generated_title("Kidding watch: ", doe.tag_number, watch_suffix),
            watch_due,
            TaskCategory.KIDDING_WATCH,
            animal_id=doe.id,
            breeding_record_id=br.id,
            title_key="kidding_watch",
            title_args={
                "tag": doe.tag_number,
                "kidding_date": ekd.isoformat(),
                "days_before": watch_offset,
                "due_date": watch_due.isoformat(),
            },
        )
    await _add_task(
        db,
        br.farm_id,
        f"Kidding due: {doe.tag_number}",
        ekd,
        TaskCategory.KIDDING_DUE,
        animal_id=doe.id,
        breeding_record_id=br.id,
        title_key="kidding_due",
        title_args={"tag": doe.tag_number, "due_date": ekd.isoformat()},
    )


async def schedule_remaining_pregnancy_moves(
    db: AsyncSession, br: BreedingRecord, doe: Animal, as_of: date
) -> None:
    """Create the pen-move duties still ahead of ``as_of`` for a pregnancy
    whose moves were deferred while the doe was in quarantine (breeding-01).

    Called by the quarantine release once it has placed her by gestation day
    (pregnancy_bucket_for): the day-100 step-up while she is still before day
    100, the DELIVERY move while she is still before day 135. A move duty
    this pregnancy already has (in any state) is never added twice.
    """
    if br.expected_kidding_date is None:
        return
    ekd = br.expected_kidding_date
    existing = set(
        (
            await db.execute(
                select(Task.title_key).where(
                    Task.farm_id == br.farm_id,
                    Task.breeding_record_id == br.id,
                    Task.category == TaskCategory.BUCKET_MOVE.value,
                )
            )
        ).scalars()
    )
    if (
        "move_to_delivery" not in existing
        and ekd - timedelta(days=GOAT_PROFILE.prepartum_move_lead_days) > as_of
    ):
        await _add_pen_move_duty(db, br, doe, ekd, to_late=False)
    if (
        "move_to_pregnancy_late" not in existing
        and ekd - timedelta(days=PREGNANCY_LATE_MOVE_DAYS_BEFORE_EKD) > as_of
    ):
        await _add_pen_move_duty(db, br, doe, ekd, to_late=True)


PREGNANCY_PENS: tuple[str, ...] = (
    Bucket.PREGNANCY_EARLY.value,
    Bucket.PREGNANCY_LATE.value,
    Bucket.DELIVERY.value,
)
LEAVE_PREGNANCY_PEN_KEY = "leave_pregnancy_pen"


async def _pre_kidding_doses_given(db: AsyncSession, doe: Animal, ekd: date) -> list[date]:
    """The days of her pre-kidding ET + TT doses inside this kidding date's
    window (register: EKD - 44 to EKD - 14)."""
    from .health import PRE_KIDDING_ET_TEMPLATE
    from .health_rounds import vaccine_dose_lines
    from .vaccine_course import PRE_KIDDING_WINDOW_END_LEAD_DAYS, PRE_KIDDING_WINDOW_START_LEAD_DAYS

    lines = await vaccine_dose_lines(
        db,
        doe.farm_id,
        [doe.id],
        since=ekd - timedelta(days=PRE_KIDDING_WINDOW_START_LEAD_DAYS),
        upto=ekd - timedelta(days=PRE_KIDDING_WINDOW_END_LEAD_DAYS),
    )
    return sorted(
        {
            line.dose_day
            for line in lines
            if not line.seller and PRE_KIDDING_ET_TEMPLATE in line.programmes
        }
    )


async def plan_pregnancy_again(
    db: AsyncSession, br: BreedingRecord, doe: Animal, *, day: date
) -> None:
    """Plan the duties of a pregnancy whose date was corrected, or that was
    opened again (quarantine-v2 round B, repair 5): its pre-kidding doses, less
    those already given inside the new window; the kit, watch and due day; and
    out of quarantine the pen her new day needs: the existing move duty for a
    doe in an earlier pregnancy pen, the recorder's own placement for one in no
    pregnancy pen. A doe in a later pen stays there."""
    if br.expected_kidding_date is None:
        return
    ekd = br.expected_kidding_date
    in_quarantine = doe.current_bucket == Bucket.QUARANTINE.value
    given = await _pre_kidding_doses_given(db, doe, ekd)
    await _schedule_pregnancy_duties(db, br, doe, ekd, as_of=day, defer_pen_moves=True, given=given)
    if in_quarantine:
        await note_late_pregnant_arrival(db, doe, gestation_day=(day - br.breeding_date).days)
        await db.flush()
        return
    needed = pregnancy_bucket_for((day - br.breeding_date).days)
    if doe.current_bucket in UNRECORDED_SERVICE_BUCKETS:
        move_animal(
            db,
            doe,
            needed,
            "Pregnancy recorded (off-farm or unrecorded service)",
            context="pregnancy_record",
            reference_date=day,
            allow_restricted_reclassification=True,
        )
    order = list(PREGNANCY_PENS)
    if doe.current_bucket in order:
        now = order.index(doe.current_bucket)
        late = order.index(Bucket.PREGNANCY_LATE.value)
        if now < late and needed != Bucket.DELIVERY.value:
            await _add_pen_move_duty(db, br, doe, ekd, to_late=True, not_before=day)
        if now < order.index(Bucket.DELIVERY.value):
            await _add_pen_move_duty(db, br, doe, ekd, to_late=False, not_before=day)
    await db.flush()


async def pen_after_no_pregnancy(db: AsyncSession, doe: Animal) -> str:
    """Where a doe with no open pregnancy leaves a pregnancy pen for: RESTING
    after a kidding or loss since she entered it, else FOUNDATION."""
    entered = (
        await db.execute(
            select(func.max(BucketMove.effective_date)).where(
                BucketMove.farm_id == doe.farm_id,
                BucketMove.animal_id == doe.id,
                BucketMove.from_bucket.not_in(PREGNANCY_PENS),
                BucketMove.to_bucket.in_(PREGNANCY_PENS),
            )
        )
    ).scalar_one_or_none()
    since = entered or date.min
    kidded = select(KiddingRecord.id).where(
        KiddingRecord.farm_id == doe.farm_id,
        KiddingRecord.doe_id == doe.id,
        KiddingRecord.date >= since,
    )
    lost = select(BreedingRecord.id).where(
        BreedingRecord.farm_id == doe.farm_id,
        BreedingRecord.doe_id == doe.id,
        BreedingRecord.loss_date >= since,
    )
    ended = (await db.execute(select(or_(kidded.exists(), lost.exists())))).scalar_one()
    return Bucket.RESTING.value if ended else Bucket.FOUNDATION.value


async def leave_pregnancy_pen_duty(db: AsyncSession, doe: Animal, *, day: date) -> None:
    """A doe in a pregnancy pen whose pregnancy never was: the duty that takes
    her out of it, once (quarantine-v2 round B, repair 5)."""
    if (
        doe.status != AnimalStatus.ACTIVE.value
        or doe.current_bucket not in PREGNANCY_PENS
        or await doe_has_open_breeding(db, doe.farm_id, doe.id)
    ):
        return
    await db.flush()
    waiting = (
        await db.execute(
            select(Task.id)
            .where(
                Task.farm_id == doe.farm_id,
                Task.animal_id == doe.id,
                Task.title_key == LEAVE_PREGNANCY_PEN_KEY,
                Task.status == TaskStatus.PENDING.value,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if waiting is not None:
        return
    bucket = await pen_after_no_pregnancy(db, doe)
    await _add_task(
        db,
        doe.farm_id,
        f"Move {doe.tag_number} to {bucket} (she is not pregnant after all)",
        day,
        TaskCategory.BUCKET_MOVE,
        animal_id=doe.id,
        title_key=LEAVE_PREGNANCY_PEN_KEY,
        title_args={"tag": doe.tag_number, "bucket": bucket, "due_date": day.isoformat()},
    )
    await db.flush()


# feeding-fu-05 (D2): the batch's arrival-rest duty names the does recorded
# in quarantine at gestation day 100 or more, so the crew watches them on
# the dry-stover days and asks the vet about concentrate (Q14). The list is
# deduplicated, in the order the does were recorded, and stops growing at
# this many tags (the feeding plan's stover line still counts every
# late-pregnant doe on it).
QUARANTINE_REST_LATE_PREGNANT_TAGS_MAX = 20


async def note_late_pregnant_arrival(db: AsyncSession, doe: Animal, *, gestation_day: int) -> bool:
    """Name ``doe`` on her purchase batch's PENDING arrival-rest duty
    (``title_args.late_pregnant_tags``) when she is in QUARANTINE at
    ``gestation_day`` 100 (pregnancy_late_day) or later. Returns whether a
    duty changed.

    A closed rest duty, a doe outside quarantine or with no purchase batch,
    a tag already listed and a full list change nothing. The English
    ``title`` keeps the protocol's own text: the pristine-protocol check of
    a quarantine re-entry compares it (api/animals.py), and the clients
    render the clause from the args (taskGen.quarantine_rest_late_pregnant).
    The caller holds the doe's row lock; the duty rows are locked here,
    after it (animal -> breeding -> task, the canonical order)."""
    if (
        doe.current_bucket != Bucket.QUARANTINE.value
        or doe.purchase_batch_id is None
        or gestation_day < GOAT_PROFILE.pregnancy_late_day
    ):
        return False
    duties = (
        (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == doe.farm_id,
                    Task.purchase_batch_id == doe.purchase_batch_id,
                    Task.title_key == QUARANTINE_REST_TITLE_KEY,
                    Task.status == TaskStatus.PENDING.value,
                )
                .order_by(Task.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    changed = False
    for duty in duties:
        args = dict(duty.title_args or {})
        raw = args.get("late_pregnant_tags")
        tags = [tag for tag in raw if isinstance(tag, str)] if isinstance(raw, list) else []
        if doe.tag_number in tags or len(tags) >= QUARANTINE_REST_LATE_PREGNANT_TAGS_MAX:
            continue
        args["late_pregnant_tags"] = [*tags, doe.tag_number]
        duty.title_args = args
        changed = True
    if changed:
        await db.flush()
    return changed


async def _kidded_since_purchase(db: AsyncSession, doe: Animal) -> bool:
    """Whether a bought doe has a kidding dated on or after her purchase."""
    if doe.purchase_date is None:
        return False
    found = (
        await db.execute(
            select(KiddingRecord.id)
            .where(
                KiddingRecord.farm_id == doe.farm_id,
                KiddingRecord.doe_id == doe.id,
                KiddingRecord.date >= doe.purchase_date,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return found is not None


async def check_estimated_service(
    db: AsyncSession,
    farm_id: int,
    doe: Animal,
    buck: Animal | None,
    *,
    estimated_service_date: date,
    confirmed_on: date,
    recorded_on: date,
    except_record_id: int | None = None,
) -> None:
    """The date rules of a pregnancy recorded from an estimated service
    (record_unrecorded_service_pregnancy), shared with the quarantine scan that
    re-dates one (services/quarantine_pregnancy). Raises ValueError."""
    profile = GOAT_PROFILE
    if estimated_service_date > confirmed_on:
        raise BreedingChronologyError(
            "The pregnancy cannot be confirmed before its estimated service date"
        )
    if (confirmed_on - estimated_service_date).days < MIN_CONFIRMATION_GESTATION_DAYS:
        raise BreedingChronologyError(
            "A pregnancy can be confirmed only from about day "
            f"{MIN_CONFIRMATION_GESTATION_DAYS} after the service — check the "
            "estimated service date"
        )
    if (recorded_on - estimated_service_date).days > profile.max_gestation_days:
        raise BreedingChronologyError(
            f"An estimated service more than {profile.max_gestation_days} days ago is "
            "longer than any goat gestation — check the estimate"
        )
    for animal, role in ((doe, "Doe"), (buck, "Buck")):
        if (
            animal is not None
            and animal.effective_dob is not None
            and estimated_service_date <= animal.effective_dob
        ):
            raise BreedingChronologyError(
                f"{role} breeding chronology cannot predate its recorded birth date"
            )
    if doe.purchase_date is not None and confirmed_on < doe.purchase_date:
        raise BreedingChronologyError(
            "The pregnancy confirmation cannot predate the doe's recorded purchase date"
        )
    latest_boundary = await _latest_doe_reproductive_boundary(
        db, farm_id, doe.id, except_record_id=except_record_id
    )
    if latest_boundary is not None and estimated_service_date <= latest_boundary:
        raise ValueError(
            f"The estimated service must be after {doe.tag_number}'s latest reproductive "
            f"event on {latest_boundary.isoformat()}"
        )
    latest_calving = await _latest_kidding_date(db, farm_id, doe.id)
    if latest_calving is not None:
        vwp_floor = latest_calving + timedelta(days=profile.voluntary_waiting_days)
        if estimated_service_date < vwp_floor:
            raise ValueError(
                f"{doe.tag_number} is inside the {profile.voluntary_waiting_days}-day "
                f"voluntary waiting period after her {profile.parturition} on "
                f"{latest_calving.isoformat()} — the estimated service cannot be "
                f"before {vwp_floor.isoformat()}"
            )


async def record_unrecorded_service_pregnancy(
    db: AsyncSession,
    farm: Farm,
    doe: Animal,
    buck: Animal | None,
    *,
    estimated_service_date: date,
    confirmed_on: date,
    recorded_on: date,
    kid_count: int | None,
    external_sire_note: str | None,
    external_sire_breed: str | None,
    has_open_breeding: bool,
    created_by_id: int | None = None,
    confirmed_by: str | None = None,
) -> BreedingRecord:
    """Record a pregnancy from an off-farm or unrecorded service (breeding-01).

    A doe bought already in kid, covered by the seller's or a neighbour's
    buck (``buck`` None: an EXTERNAL service), or found pregnant by a herd
    buck when an existing herd is onboarded (``buck`` set, owner only: a HERD
    service with an estimated date). The row is created CONFIRMED_PREGNANT on
    ``confirmed_on`` (its scan, or the seller's word checked on arrival) with
    the expected kidding ``estimated_service_date`` + 150 days.

    Deliberately not applied: the herd-sire mating gates (the buck need not
    be ACTIVE now, of sire age or weight, hold-free or in a breeding bucket),
    the 1:20 buck cap, the inbreeding fence (the mating already happened) and
    the purchase-date fence on the service date (a doe bought in kid was
    served before she arrived, and may arrive with the buck that covered
    her). Applied: a named buck in the herd on the estimated service date
    (``sire_in_herd_on``: ACTIVE, or departed strictly after it,
    breeding-fu-01), a live doe in a bucket the record can start from, no
    open service or pregnancy, a service after her birth and after her
    latest reproductive event and its voluntary waiting period, a
    confirmation on or after her purchase and at least
    MIN_CONFIRMATION_GESTATION_DAYS after the service, and a service no
    longer ago than the longest goat gestation.

    Outside quarantine she moves at once to the pregnancy bucket of her
    gestation day on ``recorded_on``; in quarantine she stays, and the batch
    release places her. In quarantine at gestation day 100 or more she is
    also named on her batch's open arrival-rest duty
    (``note_late_pregnant_arrival``, feeding-fu-05). ``confirmed_by``: whose
    word it is (PregnancyConfirmedBy; quarantine-v2 round B, repair 5: the
    seller's never ends the vet's look at arrival). The caller holds the
    doe's (and the buck's) row lock and decides who may record it
    (api/breeding.py).
    """
    profile = GOAT_PROFILE
    if doe.sex != "F":
        raise ValueError(f"{doe.tag_number} is not a doe — only a doe can carry a pregnancy")
    if doe.status != AnimalStatus.ACTIVE.value:
        raise ValueError(f"{doe.tag_number} is {doe.status.lower()} — cannot record a pregnancy")
    if doe.current_bucket not in UNRECORDED_SERVICE_BUCKETS:
        raise ValueError(
            f"{doe.tag_number} is in {doe.current_bucket} — a pregnancy can be recorded "
            "only for a doe in QUARANTINE, FOUNDATION, FEMALE_KIDS, RESTING or BREEDING"
        )
    if doe.current_bucket == Bucket.QUARANTINE.value and not await awaits_batch_release(db, doe):
        # No batch release will ever place her or any kids she has in
        # quarantine (a home-bred doe the owner isolated there, say); the
        # move out of quarantine is open to her.
        raise ValueError(
            f"{doe.tag_number} is in quarantine with no purchase-batch release pending — move "
            "her out of quarantine first, then record the pregnancy"
        )
    if has_open_breeding:
        raise ValueError(f"{doe.tag_number} already has an unresolved breeding/pregnancy")
    if doe.current_bucket == Bucket.QUARANTINE.value and await _kidded_since_purchase(db, doe):
        # She kidded during her quarantine: her batch's release takes her (and
        # her kids) to RECOVERY, whose weaning or postpartum duty is her way
        # on. A new pregnancy is recorded after that release (breeding-fu-02:
        # the API names the release with AWAITS_QUARANTINE_RELEASE).
        raise AwaitsQuarantineReleaseError(
            f"{doe.tag_number} kidded during her quarantine — record a new pregnancy after "
            "her batch's quarantine release"
        )
    if buck is not None and (buck.sex != "M" or buck.id == doe.id):
        raise ValueError("The named herd sire must be a buck")
    if buck is not None and not sire_in_herd_on(buck, estimated_service_date):
        # breeding-fu-01: a buck sold, culled or dead on or before the
        # estimated service date cannot have covered her on the farm; the
        # herd-sire picker (kind=herd_sire_of_record) never lists him.
        raise ValueError(f"{buck.tag_number} was not in the herd on the estimated service date")
    await check_estimated_service(
        db,
        farm.id,
        doe,
        buck,
        estimated_service_date=estimated_service_date,
        confirmed_on=confirmed_on,
        recorded_on=recorded_on,
    )
    if kid_count is not None and not 1 <= kid_count <= profile.max_litter_size:
        raise LitterSizeError(
            f"A goat pregnancy cannot carry more than "
            f"{profile.max_litter_size} kids (detected {kid_count})"
        )

    ekd = expected_kidding_date(estimated_service_date)
    br = BreedingRecord(
        farm_id=farm.id,
        doe_id=doe.id,
        buck_id=buck.id if buck is not None else None,
        semen_sire_name=None,
        service_origin=(
            ServiceOrigin.HERD.value if buck is not None else ServiceOrigin.EXTERNAL.value
        ),
        service_date_estimated=True,
        external_sire_note=(external_sire_note or "").strip() or None if buck is None else None,
        external_sire_breed=(external_sire_breed or "").strip() or None if buck is None else None,
        breeding_date=estimated_service_date,
        method=BreedingMethod.NATURAL.value,
        # No herd cycle: the service happened off the farm's record.
        heat_cycle_number=1,
        ultrasound_date=confirmed_on,
        ultrasound_result_date=confirmed_on,
        ultrasound_done=True,
        pregnant=True,
        kid_count_detected=kid_count,
        expected_kidding_date=ekd,
        outcome=BreedingOutcome.CONFIRMED_PREGNANT.value,
        confirmed_by=confirmed_by,
        created_by_id=created_by_id,
    )
    db.add(br)
    await db.flush()
    doe.cull_candidate = False  # she conceived — previous failures forgiven
    # A pending re-breeding prompt is answered: she is pregnant.
    for task in await _pending_tasks_for(
        db, farm.id, for_update=True, animal_id=doe.id, category=TaskCategory.REBREED.value
    ):
        if task.status == TaskStatus.PENDING.value:
            task.status = TaskStatus.DONE.value
            task.completed_by_id = created_by_id
            task.completed_at = utcnow()
            _clear_task_rejection(task)
    in_quarantine = doe.current_bucket == Bucket.QUARANTINE.value
    if not in_quarantine:
        move_animal(
            db,
            doe,
            pregnancy_bucket_for((recorded_on - estimated_service_date).days),
            "Pregnancy recorded (off-farm or unrecorded service)",
            created_by_id=created_by_id,
            context="pregnancy_record",
            reference_date=recorded_on,
            # Like the scan path: the pregnancy fact and its feed/lifecycle
            # cohort are committed together, a hold or not.
            allow_restricted_reclassification=True,
        )
    await _schedule_pregnancy_duties(
        db, br, doe, ekd, as_of=recorded_on, defer_pen_moves=in_quarantine
    )
    if in_quarantine:
        # feeding-fu-05 (D2): a late-pregnant arrival is named on her batch's
        # arrival-rest duty while it is still open.
        await note_late_pregnant_arrival(
            db, doe, gestation_day=(recorded_on - estimated_service_date).days
        )
    await db.flush()
    return br


async def record_ultrasound_result(
    db: AsyncSession,
    br: BreedingRecord,
    pregnant: bool,
    kid_count: int | None = None,
    *,
    result_date: date,
    created_by_id: int | None = None,
) -> BreedingRecord:
    """Record ultrasound outcome. Pregnant → CONFIRMED_PREGNANT + the
    pre-kidding duty set (vaccines, DELIVERY move, day-100 PREGNANCY_LATE
    move, birthing-kit check, daily kidding watch, kidding due) + move to
    PREGNANCY_EARLY. Not pregnant → FAILED + cull check. The closed
    ULTRASOUND duty is attributed to the acting user; the HEAT_WATCH duty
    closes with the answer (DONE when pregnant, service-side SKIPPED when
    not).

    Idempotent: only a PENDING record accepts a result — a double submission
    (or forged replay) must not spawn a second set of follow-up tasks. The
    caller must hold the breeding row's FOR UPDATE lock (and the doe's, in
    that order — animal → breeding → task is the canonical lock order), so
    this PENDING re-check runs against the latest committed state.
    A sold/dead doe cannot carry a pregnancy: her lingering PENDING record
    rejects the result instead of spawning tasks for a missing animal
    (mirrors record_kidding's ACTIVE guard)."""
    if br.outcome != BreedingOutcome.PENDING.value:
        return br
    doe = await _load_doe(db, br)
    if doe.status != AnimalStatus.ACTIVE.value:
        raise ValueError(
            f"{doe.tag_number} is {doe.status.lower()} — cannot record an ultrasound result"
        )
    profile = GOAT_PROFILE
    max_gestation = profile.max_gestation_days
    if result_date < br.breeding_date:
        raise ValueError("Pregnancy check result cannot predate the breeding date")
    if result_date > br.breeding_date + timedelta(days=max_gestation):
        # A result recorded after the last possible gestation day is not a
        # factual ultrasound outcome in either direction.  The positive case
        # would strand the doe with no legal kidding date; the negative case
        # would fabricate a FAILED service, distort the cull streak, and reopen
        # the doe for breeding based on an observation that cannot describe the
        # original service.  Operators can still enter a delayed record using
        # its true historical observation date inside this window.
        if pregnant:
            raise ValueError(
                "A positive pregnancy check cannot be recorded after the maximum "
                f"{max_gestation}-day gestation window"
            )
        raise ValueError(
            "A not-pregnant result cannot be recorded after the maximum "
            f"{max_gestation}-day gestation window"
        )
    if pregnant and kid_count is not None and kid_count > profile.max_litter_size:
        # Species cap on detected fetuses, mirroring record_kidding's cap on
        # the delivered litter: a goat scan may report up to 4.
        raise LitterSizeError(
            f"A goat pregnancy cannot carry more than "
            f"{profile.max_litter_size} kids (detected {kid_count})"
        )
    if not pregnant:
        # The negative path deliberately accepts results well before the
        # planned +32-day scan (see the ultrasound_date block below), but
        # "early" still has a physiological floor. A same-heat close (the
        # breeding day or the day after — the operator watched the service
        # fail) and a return to standing heat from ~day 18 onward are both
        # observable facts; a negative dated in the gap between them is not,
        # and accepting it fabricates a FAILED conception cycle: the result
        # becomes the doe's latest reproductive boundary (permitting an
        # immediate re-service), inflates derived_heat_cycle_number, and two
        # such entries wrongly flag a healthy doe as a cull candidate.
        days_since_service = (result_date - br.breeding_date).days
        if STANDING_HEAT_DAYS < days_since_service < EARLIEST_RETURN_TO_HEAT_DAYS:
            raise ValueError(
                f"A not-pregnant result {days_since_service} days after service is "
                f"not observable: standing heat ends within ~{STANDING_HEAT_DAYS} day "
                "of the service and the next heat cannot return before "
                f"~{EARLIEST_RETURN_TO_HEAT_DAYS} days"
            )
    first_check = first_planned_check_date(br)
    if pregnant and first_check is not None and result_date < first_check:
        # A scan cannot confirm a pregnancy before the planned check window, so
        # a positive result still has to wait for it. The window is the
        # service's FIRST planned check (day 32): a "not sure" recheck moves
        # the record's planned check later, never this floor (breeding-04),
        # so a pregnancy seen between day 32 and the recheck day is recorded
        # on the day it was seen.
        raise ValueError("Ultrasound result cannot predate its planned check date")
    if br.ultrasound_date is not None and result_date < br.ultrasound_date:
        # A NEGATIVE result can be factual well before the planned check: the
        # heat cycle is ~21 days, and a doe seen back in standing heat is
        # evidence the service did not hold. Recording that brings the cycle's
        # check forward to the day it was actually observed instead of forcing
        # the operator to falsify a day-32 scan date (which then pushed the
        # true re-service ~12 days late, shifting the expected kidding date
        # and every duty derived from it). A positive result reaches here only
        # after a recheck moved the planned check past the first one; it too
        # brings the check forward to the day of the scan.
        br.ultrasound_date = result_date
    br.ultrasound_done = True
    br.ultrasound_result_date = result_date
    br.pregnant = pregnant
    br.kid_count_detected = kid_count if pregnant else None

    # Locked + re-checked like skip_pending_tasks_for_animal: a concurrently
    # committed skip of the ultrasound duty must survive, never flip to DONE.
    for task in await _pending_tasks_for(
        db,
        br.farm_id,
        for_update=True,
        breeding_record_id=br.id,
        category=TaskCategory.ULTRASOUND.value,
    ):
        if task.status == TaskStatus.PENDING.value:
            task.status = TaskStatus.DONE.value
            task.completed_by_id = created_by_id
            task.completed_at = utcnow()
            _clear_task_rejection(task)

    # The return-to-heat watch is answered by the scan itself: a positive
    # result proves no heat ever returned, a negative one IS the observation
    # the window was watching for. Semantics chosen against the Task model's
    # CHECKs: ``ck_tasks_skip_state`` admits a service-side SKIPPED row
    # (skipped_at set, skipped_by_id NULL — the same shape the kidding
    # leftover sweep writes), so the negative path skips honestly instead of
    # fabricating either a user attribution or a DONE "observation" nobody
    # made; the positive path is a genuine answer attributed to the scan's
    # recorder, exactly like the ultrasound duty above.
    for task in await _pending_tasks_for(
        db,
        br.farm_id,
        for_update=True,
        breeding_record_id=br.id,
        category=TaskCategory.HEAT_WATCH.value,
    ):
        if task.status == TaskStatus.PENDING.value:
            if pregnant:
                task.status = TaskStatus.DONE.value
                task.completed_by_id = created_by_id
                task.completed_at = utcnow()
            else:
                task.status = TaskStatus.SKIPPED.value
                task.skipped_by_id = None
                task.skipped_at = utcnow()
                task.skip_reason = "assessed by ultrasound"
            _clear_task_rejection(task)

    if pregnant:
        br.outcome = BreedingOutcome.CONFIRMED_PREGNANT.value
        doe.cull_candidate = False  # she conceived — previous failures forgiven
        ekd = expected_kidding_date(br.breeding_date)
        br.expected_kidding_date = ekd
        in_quarantine = doe.current_bucket == Bucket.QUARANTINE.value
        if not in_quarantine:
            served_elsewhere = doe.current_bucket in UNRECORDED_SERVICE_BUCKETS - {
                Bucket.BREEDING.value
            }
            move_animal(
                db,
                doe,
                Bucket.PREGNANCY_EARLY.value,
                "Pregnancy confirmed",
                created_by_id=created_by_id,
                # quarantine-v2 round B, repair 5: a doe mated by accident in
                # the shed was released to a pen a service never starts from.
                context="pregnancy_record" if served_elsewhere else "ultrasound",
                reference_date=result_date,
                # A disease hold prevents physical/manual transfer, but the
                # authoritative pregnancy fact and its feed/lifecycle cohort must
                # be committed atomically in the same transaction.
                allow_restricted_reclassification=True,
            )
        # Mated by accident in the shed: her batch's release places her.
        await _schedule_pregnancy_duties(db, br, doe, ekd, defer_pen_moves=in_quarantine)
    else:
        br.outcome = BreedingOutcome.FAILED.value
        # Sessions run autoflush=False: flush so _update_cull_candidate's
        # query sees THIS failure (otherwise the flag lags one cycle behind).
        # This flush-before-check order is load-bearing — do not reorder.
        await db.flush()
        await _update_cull_candidate(db, doe, failed_limit=profile.failed_services_before_cull)

    await db.flush()
    return br


def first_planned_check_date(br: BreedingRecord) -> date | None:
    """The service's first planned pregnancy check (breeding-04).

    Every herd service is created with its check planned on
    ``planned_ultrasound_date`` (day 32), and a "not sure" recheck only ever
    moves ``ultrasound_date`` later than that day (schedule_recheck refuses a
    "not sure" scan before it), so the earlier of the two is the check the
    service was first planned for. It is the earliest day a scan may answer
    Pregnant or Not sure: before it no scan can see a pregnancy, and the
    planned check is itself the next look.

    None for a legacy row with no planned check: a pregnant result has no
    planned check to wait for there, as before breeding-04.
    """
    if br.ultrasound_date is None:
        return None
    return min(br.ultrasound_date, planned_ultrasound_date(br.breeding_date))


def latest_recheck_date(breeding_date: date) -> date:
    """The last day a pregnancy recheck may be planned for (breeding-04)."""
    return breeding_date + timedelta(days=RECHECK_LATEST_GESTATION_DAY)


def default_recheck_date(breeding_date: date, scan_date: date) -> date:
    """RECHECK_DEFAULT_DAYS after the scan that could not tell, capped at
    latest_recheck_date (breeding-04)."""
    return min(scan_date + timedelta(days=RECHECK_DEFAULT_DAYS), latest_recheck_date(breeding_date))


async def schedule_recheck(
    db: AsyncSession,
    br: BreedingRecord,
    *,
    scan_date: date,
    recheck_on: date | None,
    reason: str | None,
    actor_id: int | None,
) -> BreedingRecord:
    """A pregnancy check that could not tell (breeding-04): check again later.

    The service stays PENDING — "not sure" is neither a conception nor a
    failure, so nothing reaches the cull streak, the heat-cycle count or the
    doe's pen. The current pregnancy-check duty closes DONE (the scan was
    done), attributed to the actor; a new one is created on ``recheck_on``
    (default RECHECK_DEFAULT_DAYS after the scan, never after gestation day
    RECHECK_LATEST_GESTATION_DAY), and the record's planned check date moves
    to it. A pregnant result is still accepted from the service's first
    planned check (first_planned_check_date), so a pregnancy seen before the
    recheck day is recorded on the day it was seen. The return-to-heat watch
    stays open: it is answered by the eventual result. A RECHECK_SCHEDULED
    audit row keeps the planned date it replaced, the duties it closed and
    the reason.

    "Not sure" is an answer to the planned check or a later scan: a scan
    dated before the first planned check is refused (RecheckDateError, 422),
    so the day-32 check is never closed unperformed and no recheck falls on
    or before it. A scan dated on or after day RECHECK_LATEST_GESTATION_DAY
    is refused too: by then a scan can tell.

    A scan date that is not after the last recheck's scan is refused (409):
    it is a replay of a recorded "not sure" (a double submit), or an older
    observation entered after a newer one.

    The caller holds the doe's and the breeding row's FOR UPDATE locks
    (animal → breeding → task is the canonical lock order).
    """
    if br.outcome != BreedingOutcome.PENDING.value:
        raise ValueError(
            "Only a service still waiting for its pregnancy check can be checked again"
        )
    doe = await _load_doe(db, br)
    if doe.status != AnimalStatus.ACTIVE.value:
        raise ValueError(
            f"{doe.tag_number} is {doe.status.lower()} — cannot plan another pregnancy check"
        )
    latest = latest_recheck_date(br.breeding_date)
    first_check = first_planned_check_date(br) or planned_ultrasound_date(br.breeding_date)
    if scan_date < br.breeding_date:
        raise RecheckDateError("The scan date cannot be before the breeding date")
    if scan_date < first_check:
        # Before the first planned check no scan can see a pregnancy, and that
        # check is already the "check again": a "not sure" now would close it
        # unperformed and plan a check on a day no scan can tell, from which a
        # pregnant result would then be accepted. A doe seen back in heat is
        # recorded as not pregnant instead.
        raise RecheckDateError(
            f"The pregnancy check is planned for {first_check.isoformat()} (day "
            f"{(first_check - br.breeding_date).days} after the service); a scan "
            "before it cannot be recorded as not sure — wait for that check"
        )
    if scan_date >= latest:
        raise RecheckDateError(
            f"A pregnancy check can be planned again only until day "
            f"{RECHECK_LATEST_GESTATION_DAY} after the service ({latest.isoformat()}); "
            "by then a scan can tell — record pregnant or not pregnant"
        )
    target = (
        recheck_on if recheck_on is not None else default_recheck_date(br.breeding_date, scan_date)
    )
    if target <= scan_date:
        raise RecheckDateError("The next pregnancy check must come after the scan date")
    if target > latest:
        raise RecheckDateError(
            f"Check again no later than {latest.isoformat()} (day "
            f"{RECHECK_LATEST_GESTATION_DAY} after the service)"
        )
    last_scan = await db.scalar(
        select(func.max(BreedingRecordAudit.evidence_date)).where(
            BreedingRecordAudit.farm_id == br.farm_id,
            BreedingRecordAudit.breeding_record_id == br.id,
            BreedingRecordAudit.action == BreedingAuditAction.RECHECK_SCHEDULED.value,
        )
    )
    if last_scan is not None and scan_date <= last_scan:
        raise ValueError(
            f"A recheck was already planned after a scan on {last_scan.isoformat()} — "
            "record the next check's result, dated after it"
        )

    closed_task_ids: list[int] = []
    # Locked + re-checked like record_ultrasound_result: a concurrently
    # committed close of the duty must survive.
    for task in await _pending_tasks_for(
        db,
        br.farm_id,
        for_update=True,
        breeding_record_id=br.id,
        category=TaskCategory.ULTRASOUND.value,
    ):
        if task.status == TaskStatus.PENDING.value:
            task.status = TaskStatus.DONE.value
            task.completed_by_id = actor_id
            task.completed_at = utcnow()
            _clear_task_rejection(task)
            closed_task_ids.append(task.id)
    previous_check = br.ultrasound_date
    br.ultrasound_date = target
    await _add_task(
        db,
        br.farm_id,
        _fit_generated_title(
            "Pregnancy check again: ",
            doe.tag_number,
            f" (bred {br.breeding_date.strftime('%d-%m')}; last scan not sure)",
        ),
        target,
        TaskCategory.ULTRASOUND,
        animal_id=doe.id,
        breeding_record_id=br.id,
        title_key="pregnancy_recheck",
        title_args={
            "tag": doe.tag_number,
            "breeding_date": br.breeding_date.isoformat(),
            "due_date": target.isoformat(),
        },
    )
    clean_reason = (reason or "").strip() or None
    db.add(
        BreedingRecordAudit(
            farm_id=br.farm_id,
            breeding_record_id=br.id,
            action=BreedingAuditAction.RECHECK_SCHEDULED.value,
            from_outcome=BreedingOutcome.PENDING.value,
            to_outcome=BreedingOutcome.PENDING.value,
            previous_values={
                "ultrasound_date": (
                    previous_check.isoformat() if previous_check is not None else None
                ),
                "closed_task_ids": sorted(closed_task_ids),
            },
            evidence_date=scan_date,
            recheck_on=target,
            reason=clean_reason,
            actor_id=actor_id,
        )
    )
    await db.flush()
    return br


async def mark_unassessed(
    db: AsyncSession, br: BreedingRecord, *, closed_by_id: int
) -> BreedingRecord:
    """Close a service that can never be assessed because the doe left the herd.

    A PENDING record is an open question — "did this service take?" — and only
    an ultrasound answers it. ``record_ultrasound_result`` refuses a
    SOLD/DEAD/CULLED doe, so without a terminal state the row stayed PENDING
    forever: it held the doe's ``uq_breeding_open_pregnancy`` slot and the UI
    kept offering an "Ultrasound result" action that could only ever 409.

    UNASSESSED records exactly that the question went unanswered. Nothing is
    invented about the pregnancy (``ultrasound_done`` stays false, ``pregnant``
    stays NULL), so the row is neither a conception nor a failure to conceive —
    unlike FAILED, which would assert a negative scan that never happened.

    Only a PENDING record moves: a confirmed pregnancy is resolved by
    ``mark_aborted``, and every other outcome is already terminal. The caller
    must hold the doe's and the breeding row's FOR UPDATE locks (animal →
    breeding → task is the canonical lock order).
    """
    if br.outcome != BreedingOutcome.PENDING.value:
        return br
    doe = await _load_doe(db, br)
    if doe.status == AnimalStatus.ACTIVE.value:
        raise ValueError(
            f"{doe.tag_number} is still in the herd — record the ultrasound result instead"
        )
    br.outcome = BreedingOutcome.UNASSESSED.value
    # Locked + re-checked like mark_aborted: a worker's committed DONE
    # completion must survive — never overwrite it to SKIPPED.
    for task in await _pending_tasks_for(db, br.farm_id, for_update=True, breeding_record_id=br.id):
        if task.status == TaskStatus.PENDING.value:
            task.status = TaskStatus.SKIPPED.value
            task.skipped_by_id = closed_by_id
            task.skipped_at = utcnow()
            task.skip_reason = "Doe left the herd before the pregnancy check"
            _clear_task_rejection(task)
    await db.flush()
    return br


async def _update_cull_candidate(db: AsyncSession, doe: Animal, *, failed_limit: int) -> None:
    """`failed_limit` consecutive FAILED cycles → cull candidate flag.

    The limit (goat SPEC: 2) comes from GOAT_PROFILE.
    """
    result = await db.execute(
        select(BreedingRecord.outcome)
        .where(
            BreedingRecord.doe_id == doe.id,
            BreedingRecord.outcome != BreedingOutcome.PENDING.value,
        )
        .order_by(BreedingRecord.breeding_date.desc(), BreedingRecord.id.desc())
        .limit(failed_limit)
    )
    recent_outcomes = list(result.scalars())
    if len(recent_outcomes) == failed_limit and all(
        outcome == BreedingOutcome.FAILED.value for outcome in recent_outcomes
    ):
        doe.cull_candidate = True


async def mark_aborted(
    db: AsyncSession,
    br: BreedingRecord,
    *,
    loss_date: date,
    loss_cause: str,
    loss_notes: str | None,
    recorded_by_id: int,
    allow_late_administrative_close: bool = False,
) -> BreedingRecord:
    """Record an attributed pregnancy loss and close its operational work.

    Only a live confirmed pregnancy can abort: a PENDING/FAILED record is a
    no-op, and a pregnancy that already kidded can never be 'aborted' after
    the fact (that falsifies stats and wrongly removes the doe from
    RECOVERY). The caller must hold the breeding row's FOR UPDATE lock (and
    the doe's, in that order — animal → breeding → task), so both re-checks
    below run against the latest committed state."""
    if br.outcome != BreedingOutcome.CONFIRMED_PREGNANT.value:
        return br
    if await _kidding_record_of(db, br) is not None:
        return br
    if loss_cause not in PREGNANCY_LOSS_CAUSES:
        raise ValueError("Unknown pregnancy loss cause")
    if loss_date < br.breeding_date:
        raise ValueError("Pregnancy loss date cannot be before the breeding date")
    if br.ultrasound_result_date is not None and loss_date < br.ultrasound_result_date:
        raise ValueError("Pregnancy loss date cannot be before pregnancy confirmation")
    max_gestation = GOAT_PROFILE.max_gestation_days
    # breeding-fu-01: a loss is accepted for as long as a kidding is. An
    # estimated service date (a seller's "six months pregnant") can be months
    # off, so record_kidding anchors such a pregnancy on its confirmation, the
    # day the farm did observe; its loss window ends on the same day,
    # confirmation + max gestation (ck_breeding_loss_within_max_gestation
    # holds the same line). A farm service keeps its service date + max
    # gestation.
    loss_anchor = br.breeding_date
    anchored_on_confirmation = False
    if br.service_date_estimated and br.ultrasound_result_date is not None:
        loss_anchor = br.ultrasound_result_date
        anchored_on_confirmation = True
    if loss_date > loss_anchor + timedelta(days=max_gestation) and not (
        allow_late_administrative_close
    ):
        raise ValueError(
            f"Pregnancy loss date cannot be after the maximum {max_gestation}-day gestation window"
            + (
                " from the pregnancy's confirmation (its service date is an estimate)"
                if anchored_on_confirmation
                else ""
            )
        )
    clean_notes = (loss_notes or "").strip() or None
    if clean_notes is not None and len(clean_notes) > 4_000:
        raise ValueError("Pregnancy loss notes cannot exceed 4000 characters")

    br.outcome = BreedingOutcome.ABORTED.value
    br.pregnant = False
    br.loss_date = loss_date
    br.loss_cause = loss_cause
    br.loss_notes = clean_notes
    br.loss_recorded_by_id = recorded_by_id
    br.loss_recorded_at = utcnow()
    doe = await _load_doe(db, br)
    if doe.status == AnimalStatus.ACTIVE.value:
        # breeding-01: a doe bought in kid who loses the pregnancy while still
        # in quarantine stays there (the batch release decides where she goes,
        # and QUARANTINE has no RESTING exit); her rest still starts at the
        # loss, so the re-breeding prompt below is scheduled all the same.
        if doe.current_bucket != Bucket.QUARANTINE.value:
            move_animal(
                db,
                doe,
                Bucket.RESTING.value,
                "Pregnancy aborted",
                created_by_id=recorded_by_id,
                context="abortion",
                reference_date=loss_date,
                # This is a domain reclassification caused by the recorded
                # loss, not a health clearance or an operator-requested move.
                allow_restricted_reclassification=True,
            )
        # an abortion is the third RESTING entry, and the only one that never prompted the next
        # service — the doe silently dropped off the breeding board. Her rest starts at the loss, so
        # the re-breeding duty follows the same flush window as weaning and the no-survivor
        # postpartum recovery. The helper re-dates any still-open REBREED duty instead of stacking a
        # second one, and a later service completes the prompt (see record_breeding).
        await _schedule_rebreed(
            db,
            br.farm_id,
            doe,
            loss_date + timedelta(days=REBREED_AFTER_RESTING_DAYS),
        )
    # Locked + re-checked like skip_pending_tasks_for_animal: a worker's
    # committed DONE completion must survive — never overwrite it to SKIPPED.
    for task in await _pending_tasks_for(db, br.farm_id, for_update=True, breeding_record_id=br.id):
        if task.status == TaskStatus.PENDING.value:
            task.status = TaskStatus.SKIPPED.value
            task.skipped_by_id = recorded_by_id
            task.skipped_at = utcnow()
            task.skip_reason = "Pregnancy aborted"
            _clear_task_rejection(task)
    await db.flush()
    return br
