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
can still add any active animal explicitly, with a reason.
"""

from collections.abc import Sequence
from datetime import date, datetime

from sqlalchemy import and_, exists, func, insert, literal, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    Animal,
    AnimalStatus,
    Bucket,
    Farm,
    HealthEvent,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
    VaccineTemplate,
)
from ..utils import add_months, today, utcnow
from .health import _booster_interval, target_matches_template, template_names_for_task

# A dose recorded within this fraction of its programme's repeat interval
# before a round's snapshot already covers that round (FMD and deworming
# repeat 6-monthly, so 3 months; PPR, ET, HS, Goat Pox and CCPP yearly, so 6).
# For a programme with a booster interval (FMD, ET, HS, Goat Pox) a lone
# first dose counts only until its booster date, and a vet-set next-due date
# on the animal's latest dose ends the credit on that date: see
# precredit_recent_coverage. Clinical default pending the farm vet's
# confirmation (docs/domain.md).
PRECREDIT_REPEAT_FRACTION = 0.5


def is_herd_round(task: Task) -> bool:
    return (
        task.category in ("VACCINE", "DEWORMING")
        and task.animal_id is None
        and task.purchase_batch_id is None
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
    type, linked to the component's schedule template and dated after
    ``snapshot_day`` minus half that template's repeat interval: a quarantine
    protocol dose, a department-camp dose or an earlier off-round dose. The
    coverage row points at that real event, so the evidence stays auditable.

    Only the animal's latest dose of the template (on or before
    ``snapshot_day``) can qualify, because the per-animal schedule
    (vaccination_schedule_for_animal) derives the programme's status from
    that dose alone. When it carries a vet-set next-due date (the schema
    requires a next-due authority with every next-due date), that date is
    authoritative exactly as on the schedule: the dose qualifies only while
    the date is still after ``snapshot_day``. From that date on the schedule
    shows the vet-ordered repeat due or OVERDUE, so the round asks for it; an
    earlier dose without a vet date never stands in for it. The vet's date
    only ever shortens the credit: a dose older than the window is still
    asked for, as before health-02, to keep the herd on one cycle.

    A programme with a booster interval (FMD, ET, HS and Goat Pox as seeded)
    is primed by two doses, the second on the booster date: the first dose
    plus ``_booster_interval(booster_weeks)``, exactly the date the per-animal
    schedule (vaccination_schedule_for_animal) shows. A dose that follows an
    earlier dose of the same template completes the primary course and
    qualifies like any other. A lone first dose — the quarantine protocol's
    single ET+TT, Goat Pox or FMD dose, a first camp dose — qualifies only
    while its booster date is still after ``snapshot_day``: the animal is
    then protected and owes nothing before that date, so a round dose now
    would be a premature second dose that the schedule would then count as
    the booster, hiding the real one. A vet-set next-due date on the lone
    dose replaces the computed booster date, as on the schedule (which then
    never reports the booster missed). That booster is given on its own date
    (the schedule shows it; health-03's booster rounds are planned to put it
    on the duty board). From the booster date on, the lone dose is not
    credited and the round's dose is the booster, due (on that day) or
    overdue (after it, when the schedule shows OVERDUE). So a round never
    asks for a booster programme's dose before the animal's own booster
    date, unless a vet-set date reaches past the window. PPR, CCPP and
    deworming have no booster and credit a lone dose.

    Set based: one INSERT ... SELECT per component over the round's targets,
    never hydrating the herd's clinical history. Targets already covered
    for the component are left alone; ``animal_ids`` limits the credit to
    newly added members (an explicit addition is credited like a snapshot).
    """
    templates = (
        await db.execute(
            select(
                VaccineTemplate.name,
                VaccineTemplate.id,
                VaccineTemplate.repeat_months,
                VaccineTemplate.booster_weeks,
            ).where(VaccineTemplate.name.in_(round_.required_components))
        )
    ).all()
    member_filter = [HealthEvent.animal_id.in_(list(animal_ids))] if animal_ids is not None else []
    for name, template_id, repeat_months, booster_weeks in templates:
        if not repeat_months or repeat_months <= 0:
            continue
        window_start = add_months(snapshot_day, -(float(repeat_months) * PRECREDIT_REPEAT_FRACTION))
        # Served by ix_health_events_animal_template_latest. The schedule
        # template's type constraint already confines these probes to
        # VACCINE / DEWORMING rows, exactly the per-animal schedule's dose set.
        later_dose = aliased(HealthEvent, name="later_dose")
        dose_status: list[ColumnElement[bool]] = [
            # The schedule reads the programme's status from the latest dose
            # alone, so only that dose can credit the round.
            ~exists().where(
                later_dose.animal_id == HealthEvent.animal_id,
                later_dose.farm_id == HealthEvent.farm_id,
                later_dose.schedule_template_id == template_id,
                later_dose.date <= snapshot_day,
                tuple_(later_dose.date, later_dose.id) > tuple_(HealthEvent.date, HealthEvent.id),
            ),
            # A vet-set next-due date is authoritative, as on the schedule:
            # on that date the vet-ordered dose is due, so the round asks.
            or_(HealthEvent.next_due_date.is_(None), HealthEvent.next_due_date > snapshot_day),
        ]
        if booster_weeks:
            prior_dose = aliased(HealthEvent, name="prior_dose")
            # A lone dose dated after this day has its booster date (dose +
            # interval) still after snapshot_day: the schedule shows it DONE
            # with the booster ahead, so the round must not ask for it yet.
            booster_not_yet_due_after = snapshot_day - _booster_interval(float(booster_weeks))
            dose_status.append(
                or_(
                    exists().where(
                        prior_dose.animal_id == HealthEvent.animal_id,
                        prior_dose.farm_id == HealthEvent.farm_id,
                        prior_dose.schedule_template_id == template_id,
                        tuple_(prior_dose.date, prior_dose.id)
                        < tuple_(HealthEvent.date, HealthEvent.id),
                    ),
                    # A lone dose with a vet-set next-due date: the vet's
                    # date replaces the booster date (checked above).
                    HealthEvent.next_due_date.is_not(None),
                    HealthEvent.date > booster_not_yet_due_after,
                )
            )
        latest_dose = (
            select(
                literal(round_.task_id),
                HealthEvent.animal_id,
                literal(name),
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
                HealthEvent.farm_id == round_.farm_id,
                HealthEvent.schedule_template_id == template_id,
                HealthEvent.type == category,
                HealthEvent.date > window_start,
                HealthEvent.date <= snapshot_day,
                *dose_status,
                *member_filter,
                ~exists().where(
                    HealthRoundCoverage.task_id == round_.task_id,
                    HealthRoundCoverage.animal_id == HealthEvent.animal_id,
                    HealthRoundCoverage.component == name,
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
    """
    current = await db.get(HealthRound, task.id)
    if current is not None:
        return current
    if not is_herd_round(task) or task.status != "PENDING":
        raise ValueError("Only a pending herd health duty can start a round")
    components = template_names_for_task(task.title, task.category)
    if not components:
        raise ValueError("Declare a recognized vaccine/deworming programme before starting a round")
    if snapshot_day is None:
        farm = await db.get(Farm, task.farm_id)
        snapshot_day = today(farm.timezone) if farm is not None else today()
    locked_ids = (
        (
            await db.execute(
                select(Animal.id)
                .where(round_eligibility_clause(task.farm_id))
                .order_by(Animal.id)
                .with_for_update(read=True, key_share=True)
            )
        )
        .scalars()
        .all()
    )
    if not locked_ids:
        raise ValueError(
            "No active animal outside batch quarantine can join this round; "
            "batch quarantine animals follow their quarantine protocol"
        )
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
            .where(round_eligibility_clause(task.farm_id))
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
        raise ValueError("No active animal outside batch quarantine can join this round")
    await precredit_recent_coverage(
        db, current, task.category, snapshot_day, credited_at=snapshot_at
    )
    return current


def recorded_components(round_: HealthRound, target: str, template_name: str | None) -> list[str]:
    """An explicit combined target covers both; a blank covers one chosen item."""
    if target.strip():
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
