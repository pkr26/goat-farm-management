"""Dashboard: herd counts by bucket, today's + overdue tasks, kiddings overdue
or due within 14 days, ultrasounds due in 7 days, cull candidates,
ready-to-move suggestions, recent weight records — plus the reports page (herd
summary, breeding performance, mortality). Read-only aggregates per farm.

Every section is filtered by the caller's effective permissions exactly as
``_shared.animal_out`` filters an animal profile: an aggregate view is not a
side door around field-level authorization.
"""

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import ScalarSelect, Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload
from sqlalchemy.sql.elements import ColumnElement

from ..deps import CurrentFarm, CurrentUser, DbSession, require_perm
from ..models import (
    Animal,
    AnimalStatus,
    BreedingOutcome,
    BreedingRecord,
    BucketDefinition,
    InsurancePolicy,
    KiddingRecord,
    KidEntry,
    KidStatus,
    MovementRestrictionAction,
    Task,
    TaskCategory,
    WeightRecord,
)
from ..models.finance import INSURANCE_STATUS_ACTIVE
from ..models.helpers import (
    ASSESSED_OUTCOMES,
    CONCEIVED_OUTCOMES,
    herd_recorded_service_clause,
)
from ..schemas.common import COMMON_ERROR_RESPONSES
from ..schemas.dashboard import (
    BreedingStatsOut,
    BucketCountOut,
    BucketReportRow,
    DashboardAdvisoryOut,
    DashboardOut,
    InsuranceExpiringOut,
    MortalityOut,
    MoveSuggestionOut,
    ReportsOut,
    RestrictedAnimalOut,
)
from ..schemas.summaries import (
    AnimalIdentityOut,
    DashboardKiddingDueOut,
    DashboardWeightOut,
)
from ..services import actionable_pending_task_predicate, ready_to_move_suggestions, task_scope
from ..services.dashboard import bakrid_hold_advisory
from ..utils import today
from ._shared import display_tick_drug, release_displays, task_out

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"], responses=COMMON_ERROR_RESPONSES)

DASHBOARD_PERM = Annotated[set[str], Depends(require_perm("dashboard.view"))]
REPORTS_PERM = Annotated[set[str], Depends(require_perm("reports.view"))]
DASHBOARD_PREVIEW_LIMIT = 100

# Statuses that are clinical outcomes rather than inventory facts. The
# reports payload withholds these from callers without health.view, the same
# way the mortality block is withheld.
_CLINICAL_OUTCOME_STATUSES = frozenset({AnimalStatus.DEAD.value, AnimalStatus.CULLED.value})
RECENT_WEIGHTS_LIMIT = 10
KIDDING_DUE_WINDOW_DAYS = 14
# Pending pregnancy-check scans due on or before today + this many days
# (overdue scans included) fill the Ultrasounds card.
ULTRASOUND_DUE_WINDOW_DAYS = 7
# Insurance is money at risk: policies renewing inside this window are the
# dashboard's cue to start the insurer's paperwork.
INSURANCE_EXPIRING_WINDOW_DAYS = 60

DASHBOARD_TASK_LOADS = (
    joinedload(Task.assigned_role),
    joinedload(Task.assigned_user),
    joinedload(Task.animal),
)


def _animal_identity_out(animal: Animal) -> AnimalIdentityOut:
    return AnimalIdentityOut.model_validate(animal)


def _exact_total(base: Select[Any]) -> ScalarSelect[int]:
    """The preview's full-result count, computed inside the preview statement.

    ``func.count().over()`` yields the same number, but an unpartitioned window
    aggregate must drain its whole input before the LIMIT can emit anything: a
    10-row weight preview pushed every weight record the farm ever wrote
    through the WindowAgg and spilled to temp files. An uncorrelated scalar
    subquery is evaluated once, keeps the total exact and in the same round
    trip, and leaves the preview itself bounded by its own LIMIT.
    """
    return select(func.count()).select_from(base.order_by(None).subquery()).scalar_subquery()


async def _task_preview(
    db: AsyncSession,
    base: Select[tuple[Task]],
    *,
    predicates: tuple[ColumnElement[bool], ...],
    order_by: tuple[Any, ...],
) -> tuple[list[Task], int]:
    """Exact count plus a bounded, relationship-complete task preview."""
    stmt = base.where(*predicates)
    rows = (
        await db.execute(
            stmt.add_columns(_exact_total(stmt).label("preview_total"))
            .options(*DASHBOARD_TASK_LOADS)
            .order_by(*order_by)
            .limit(DASHBOARD_PREVIEW_LIMIT)
        )
    ).all()
    return [row[0] for row in rows], int(rows[0].preview_total) if rows else 0


async def _cull_preview(db: AsyncSession, farm_id: int) -> tuple[list[Animal], int]:
    # quarantine-v2 round B (R72): a goat with a breeding bar stays on the
    # cull list whatever her cull flag says (a conception never clears a bar).
    from ..services.bars import live_bar_clause

    base = select(Animal).where(
        Animal.farm_id == farm_id,
        or_(Animal.cull_candidate.is_(True), live_bar_clause(Animal.id)),
        Animal.status == AnimalStatus.ACTIVE.value,
    )
    rows = (
        await db.execute(
            base.add_columns(_exact_total(base).label("preview_total"))
            .order_by(Animal.tag_number, Animal.id)
            .limit(DASHBOARD_PREVIEW_LIMIT)
        )
    ).all()
    return [row[0] for row in rows], int(rows[0].preview_total) if rows else 0


async def _kidding_due_preview(
    db: AsyncSession, farm_id: int, reference_date: date
) -> tuple[list[DashboardKiddingDueOut], int]:
    """Kiddings already overdue plus those falling due inside the window.

    An overdue pregnancy is the more urgent of the two — nobody has recorded a
    kidding for a doe who was due — so it stays on the panel. But a single
    ``expected_kidding_date <= today + 14`` query ordered ascending gave the
    whole preview to the oldest overdue rows: a farm carrying a backlog of more
    than ``DASHBOARD_PREVIEW_LIMIT`` of them could not see a single upcoming
    kidding, which is what the panel exists for. Each side is therefore fetched
    nearest-to-today first and capped at half the preview, with whatever
    capacity one side leaves unused handed to the other; the rows themselves
    are returned in due-date order, most overdue first.
    """
    no_kidding = ~(
        select(KiddingRecord.id)
        .where(KiddingRecord.breeding_record_id == BreedingRecord.id)
        .correlate(BreedingRecord)
        .exists()
    )
    base = (
        select(
            BreedingRecord.id,
            BreedingRecord.doe_id,
            Animal.tag_number.label("doe_tag"),
            BreedingRecord.expected_kidding_date,
        )
        .join(Animal, BreedingRecord.doe_id == Animal.id)
        .where(
            BreedingRecord.farm_id == farm_id,
            BreedingRecord.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value,
            # Defensive: pregnancies of sold/dead does are auto-resolved on
            # the status change, but legacy phantom rows must never list here.
            Animal.status == AnimalStatus.ACTIVE.value,
            no_kidding,
        )
    )

    async def _side(stmt: Select[Any], *order_by: Any) -> tuple[list[Any], int]:
        rows = (
            await db.execute(
                stmt.add_columns(_exact_total(stmt).label("preview_total"))
                .order_by(*order_by)
                .limit(DASHBOARD_PREVIEW_LIMIT)
            )
        ).all()
        return list(rows), int(rows[0].preview_total) if rows else 0

    overdue_rows, overdue_total = await _side(
        base.where(BreedingRecord.expected_kidding_date < reference_date),
        BreedingRecord.expected_kidding_date.desc(),
        BreedingRecord.id.desc(),
    )
    upcoming_rows, upcoming_total = await _side(
        base.where(
            BreedingRecord.expected_kidding_date >= reference_date,
            BreedingRecord.expected_kidding_date
            <= reference_date + timedelta(days=KIDDING_DUE_WINDOW_DAYS),
        ),
        BreedingRecord.expected_kidding_date,
        BreedingRecord.id,
    )
    overdue_take = min(
        len(overdue_rows),
        max(DASHBOARD_PREVIEW_LIMIT // 2, DASHBOARD_PREVIEW_LIMIT - len(upcoming_rows)),
    )
    upcoming_take = min(len(upcoming_rows), DASHBOARD_PREVIEW_LIMIT - overdue_take)
    # The overdue side was fetched newest-first to keep the freshest misses;
    # reversing restores the ascending due-date order the panel renders.
    rows = [*reversed(overdue_rows[:overdue_take]), *upcoming_rows[:upcoming_take]]
    return [
        DashboardKiddingDueOut(
            id=row.id,
            doe_id=row.doe_id,
            doe_tag=row.doe_tag,
            expected_kidding_date=row.expected_kidding_date,
        )
        for row in rows
    ], overdue_total + upcoming_total


@router.get("")
async def dashboard(
    db: DbSession, user: CurrentUser, farm: CurrentFarm, perms: DASHBOARD_PERM
) -> DashboardOut:
    """Exact herd counts plus deterministic, bounded operational previews.

    Each ``*_total`` is calculated in the same SQL statement as its list.
    Operational lists contain at most ``preview_limit`` rows; recent weights
    use ``recent_weights_limit``. The dedicated tasks, breeding and animals
    pages remain the full paginated/history views.

    Sections carrying a breeding-programme judgement — kiddings due,
    ultrasounds due, cull candidates and the suggestions derived from
    breeding readiness or an open pregnancy — need ``breeding.view``
    (suggestions additionally ``animals.view``, since every one names the
    animal and its exact weight),
    the same permissions that govern ``cull_candidate`` / ``is_breeding_ready``
    / ``is_currently_pregnant`` in ``animal_out``. A caller without a section's
    gate gets an empty list and a null total rather than a 403, so the page
    still renders for e.g. the cleaner preset. Kiddings and ultrasounds due are
    farm-wide: the scans are read from every pending ULTRASOUND duty on the
    farm, not from the caller's duty board, which only the task sections
    (``tasks.view``) follow.

    The herd-summary block — bucket occupancy (the breeding-programme buckets
    among them), the active total and the sex split — restate animal-register
    facts the animals pages hold behind ``animals.view``, so it is withheld
    the same way (null fields, not zeros) without that permission.

    Recent weights are per-animal weight/BCS rows with the animal's identity,
    so they need ``animals.view`` — the permission that guards weight history
    on the animal pages — and are withheld (empty list, null total) without it.

    The insurance-expiring block summarizes the finance register (policy
    numbers, cover, renewal dates), so it follows the register's own
    ``finance.view`` gate with the same withheld-not-empty convention.

    The optional ``advisory`` (Bakrid hold window) restates herd composition,
    so it follows the herd summary's ``animals.view`` gate (null without it).
    """
    can_view_animals = "animals.view" in perms
    buckets: list[BucketCountOut] | None = None
    total_active: int | None = None
    sex_counts: dict[str, int] | None = None
    if can_view_animals:
        defs = list(
            (
                await db.execute(select(BucketDefinition).order_by(BucketDefinition.sort_order))
            ).scalars()
        )
        counts: dict[str, int] = {d.code: 0 for d in defs}
        sexes: dict[str, int] = {"M": 0, "F": 0}
        active_count_rows = (
            await db.execute(
                select(Animal.current_bucket, Animal.sex, func.count())
                .where(Animal.farm_id == farm.id, Animal.status == AnimalStatus.ACTIVE.value)
                .group_by(Animal.current_bucket, Animal.sex)
            )
        ).all()
        for bucket, sex, count in active_count_rows:
            counts[str(bucket)] = counts.get(str(bucket), 0) + int(count)
            sexes[str(sex)] = sexes.get(str(sex), 0) + int(count)
        buckets = [
            BucketCountOut(code=d.code, name=d.name, count=counts.get(d.code, 0)) for d in defs
        ]
        total_active = sum(counts.values())
        sex_counts = sexes

    now = today(farm.timezone)
    can_view_breeding = "breeding.view" in perms
    todays_tasks: list[Task] = []
    overdue_tasks: list[Task] = []
    # None (not 0) when the section is withheld — rendering a permission gate
    # as a factual zero would let herd decisions ride on truncated data (see
    # cull_candidates below).
    todays_tasks_total: int | None = None
    overdue_tasks_total: int | None = None
    if "tasks.view" in perms:
        # The duty board's scope: a tasks.view_all holder (the Farm Manager,
        # duties-03) counts the whole team's open and overdue duties, so the
        # panel never says "Nothing due today" while the crew is behind.
        pending = (await task_scope(db, farm, user, perms=perms)).where(
            actionable_pending_task_predicate()
        )
        todays_tasks, todays_tasks_total = await _task_preview(
            db,
            pending,
            predicates=(Task.due_date == now,),
            order_by=(Task.id,),
        )
        overdue_tasks, overdue_tasks_total = await _task_preview(
            db,
            pending,
            predicates=(Task.due_date < now,),
            order_by=(Task.due_date, Task.id),
        )

    # Pregnancy checks are a farm-wide breeding fact, like the kiddings card
    # beside them, so the section follows breeding.view (the owner holds it
    # implicitly), not the caller's duty scope: ULTRASOUND duties route to
    # the Veterinarian (TASK_CATEGORY_ROLE_MAP), and reading the caller's own
    # board told the feeder, cleaner and accountant "No ultrasounds due" while
    # scans were pending, and hid them from the read-only Auditor (ui-bug-07).
    # Without breeding.view the section is withheld (empty list, None total),
    # never a factual 0.
    ultrasounds_due: list[Task] = []
    ultrasounds_due_total: int | None = None
    if can_view_breeding:
        ultrasounds_due, ultrasounds_due_total = await _task_preview(
            db,
            select(Task).where(Task.farm_id == farm.id, actionable_pending_task_predicate()),
            predicates=(
                Task.category == TaskCategory.ULTRASOUND.value,
                Task.due_date <= now + timedelta(days=ULTRASOUND_DUE_WINDOW_DAYS),
            ),
            order_by=(Task.due_date, Task.id),
        )

    # Active policies renewing inside the window — including one whose
    # renewal date has already passed, the same "overdue stays on the panel"
    # rule as kiddings_due: a still-active policy past its renewal is the
    # most urgent money at risk the block exists to surface. Insurance sums
    # are finance facts, so the section follows the finance.view gate of the
    # register it summarizes (withheld = empty list, None total — the
    # permission gate must never render as a factual "no policies").
    insurance_expiring: list[InsuranceExpiringOut] = []
    insurance_expiring_total: int | None = None
    if "finance.view" in perms:
        expiring = (
            select(
                InsurancePolicy.id,
                InsurancePolicy.policy_number,
                InsurancePolicy.insurer,
                InsurancePolicy.renewal_date,
                # Per-animal policies must serialize their animal_id too.
                InsurancePolicy.animal_id,
                Animal.tag_number.label("animal_tag"),
            )
            .outerjoin(Animal, InsurancePolicy.animal_id == Animal.id)
            .where(
                InsurancePolicy.farm_id == farm.id,
                InsurancePolicy.status == INSURANCE_STATUS_ACTIVE,
                InsurancePolicy.renewal_date
                <= now + timedelta(days=INSURANCE_EXPIRING_WINDOW_DAYS),
            )
        )
        expiring_rows = (
            await db.execute(
                expiring.add_columns(_exact_total(expiring).label("preview_total"))
                .order_by(InsurancePolicy.renewal_date, InsurancePolicy.id)
                .limit(DASHBOARD_PREVIEW_LIMIT)
            )
        ).all()
        insurance_expiring_total = int(expiring_rows[0].preview_total) if expiring_rows else 0
        insurance_expiring = [
            InsuranceExpiringOut(
                id=row.id,
                policy_number=row.policy_number,
                insurer=row.insurer,
                renewal_date=row.renewal_date,
                animal_id=row.animal_id,
                animal_tag=row.animal_tag,
            )
            for row in expiring_rows
        ]

    kiddings_due: list[DashboardKiddingDueOut] = []
    # None (not 0) when withheld — same convention as the task totals above.
    kiddings_due_total: int | None = None
    cull_candidates: list[Animal] = []
    # None (not 0) when the section is withheld: rendering a permission gate
    # as a factual zero would let herd decisions ride on truncated data.
    cull_candidates_total: int | None = None
    if can_view_breeding:
        kiddings_due, kiddings_due_total = await _kidding_due_preview(db, farm.id, now)
        cull_candidates, cull_candidates_total = await _cull_preview(db, farm.id)
    # Every suggestion carries the animal's tag and name, and the sell reason
    # embeds its exact latest weight ("25.0 mo, 25.0 kg — market ready") —
    # the same weight/identity pair `recent_weights` withholds two blocks
    # below. Acting on a suggestion needs animals.move, which depends on
    # animals.view (permissions.PERMISSION_DEPENDENCIES), so a caller without
    # it could never use these rows anyway.
    suggestions: list[dict[str, object]] = []
    # None (not 0) when withheld — same convention as the task totals above.
    suggestions_total: int | None = None
    if can_view_animals:
        suggestions, suggestions_total = await ready_to_move_suggestions(
            db, farm, limit=DASHBOARD_PREVIEW_LIMIT, include_breeding=can_view_breeding
        )

    # Weight records (weight/BCS plus the animal's identity) live behind
    # animals.view everywhere else — the animal list and profile refuse a
    # caller without it — so the aggregate view must not become the side door
    # the module docstring rules out. Withheld means an empty list and a None
    # total (not 0), following the cull_candidates convention above.
    recent_weight_rows: Sequence[Any] = []
    recent_weights_total: int | None = None
    if can_view_animals:
        recent_weights_stmt = (
            select(WeightRecord, Animal)
            .join(Animal, WeightRecord.animal_id == Animal.id)
            .where(Animal.farm_id == farm.id)
        )
        recent_weight_rows = (
            await db.execute(
                recent_weights_stmt.add_columns(
                    _exact_total(recent_weights_stmt).label("preview_total")
                )
                .order_by(WeightRecord.date.desc(), WeightRecord.id.desc())
                .limit(RECENT_WEIGHTS_LIMIT)
            )
        ).all()
        recent_weights_total = int(recent_weight_rows[0].preview_total) if recent_weight_rows else 0
    status_rows = (
        await db.execute(
            select(Animal.status, func.count())
            .where(Animal.farm_id == farm.id)
            .group_by(Animal.status)
            # A bare GROUP BY emits rows in hash-table order; the response is a
            # dict the UI iterates verbatim, so pin the row order.
            .order_by(Animal.status)
        )
    ).all()
    status_totals = {str(status): int(count) for status, count in status_rows}
    can_view_health = "health.view" in perms

    # Animals frozen by an active movement restriction / disease hold. The
    # hold silently blocks move, breeding, sale and cull until a referenced
    # clearance, and its only other surface is per-animal — so this list is
    # what makes a forgotten hold visible farm-wide. Identity + bucket are
    # already animals.view facts everywhere else; the clinical reason stays
    # behind health.view exactly like restriction_reason on the profile.
    restricted_animals: list[RestrictedAnimalOut] = []
    restricted_animals_total: int | None = None
    if can_view_animals:
        held = select(Animal).where(
            Animal.farm_id == farm.id,
            Animal.status == AnimalStatus.ACTIVE.value,
            or_(
                Animal.movement_restricted.is_(True),
                Animal.suspected_scheduled_disease.is_(True),
            ),
        )
        held_rows = (
            await db.execute(
                held.add_columns(_exact_total(held).label("preview_total"))
                .execution_options(populate_existing=True)
                .order_by(Animal.tag_number, Animal.id)
                .limit(DASHBOARD_PREVIEW_LIMIT)
            )
        ).all()
        restricted_animals_total = int(held_rows[0].preview_total) if held_rows else 0
        placed_dates: dict[int, Any] = {}
        if held_rows:
            placed_rows = (
                await db.execute(
                    select(
                        MovementRestrictionAction.animal_id,
                        func.max(MovementRestrictionAction.acted_at),
                    )
                    .where(
                        MovementRestrictionAction.farm_id == farm.id,
                        MovementRestrictionAction.animal_id.in_([row[0].id for row in held_rows]),
                        MovementRestrictionAction.action == "PLACED",
                    )
                    .group_by(MovementRestrictionAction.animal_id)
                )
            ).all()
            placed_dates = {animal_id: acted_at for animal_id, acted_at in placed_rows}  # noqa: C416 — Row-typed rows need the comprehension for mypy's stubs
        restricted_animals = [
            RestrictedAnimalOut(
                animal=_animal_identity_out(row[0]),
                current_bucket=row[0].current_bucket,
                held_since=placed_dates.get(row[0].id),
                reason=(
                    (row[0].restriction_reason or row[0].suspected_disease)
                    if can_view_health
                    else None
                ),
            )
            for row in held_rows
        ]

    # Bakrid advisory (only in the 5 months before Bakrid): a herd-composition
    # fact (counts of the males of Qurbani age on Bakrid day, and of those
    # finishing too young), so it follows the herd-summary block's
    # animals.view gate.
    advisory = await bakrid_hold_advisory(db, farm) if can_view_animals else None
    # animals-fu-01: a pending day-45 release in these previews names its
    # pens and exceptions, read for all of them at once.
    releases = await release_displays(db, farm, [*todays_tasks, *overdue_tasks])
    tick_drug = await display_tick_drug(db, farm, [*todays_tasks, *overdue_tasks])

    return DashboardOut(
        buckets=buckets,
        total_active=total_active,
        sex_counts=sex_counts,
        # DEAD/CULLED are clinical outcomes, not inventory facts. `reports`
        # already withholds exactly these from a caller without health.view;
        # returning them here handed the same figures back through the other
        # endpoint, so an aggregate view became a side door around field-level
        # authorization. Apply the identical convention.
        status_totals=(
            {
                status: count
                for status, count in status_totals.items()
                if (can_view_health if status in _CLINICAL_OUTCOME_STATUSES else can_view_animals)
            }
        ),
        todays_tasks=[task_out(t, releases.get(t.id), tick_drug) for t in todays_tasks],
        todays_tasks_total=todays_tasks_total,
        overdue_tasks=[task_out(t, releases.get(t.id), tick_drug) for t in overdue_tasks],
        overdue_tasks_total=overdue_tasks_total,
        ultrasounds_due=[task_out(t) for t in ultrasounds_due],
        ultrasounds_due_total=ultrasounds_due_total,
        kiddings_due=kiddings_due,
        kiddings_due_total=kiddings_due_total,
        cull_candidates=[_animal_identity_out(a) for a in cull_candidates],
        cull_candidates_total=cull_candidates_total,
        suggestions=[MoveSuggestionOut.model_validate(s) for s in suggestions],
        suggestions_total=suggestions_total,
        restricted_animals=restricted_animals,
        restricted_animals_total=restricted_animals_total,
        recent_weights=[
            DashboardWeightOut(
                id=row[0].id,
                date=row[0].date,
                weight_kg=row[0].weight_kg,
                bcs=row[0].bcs,
                animal=_animal_identity_out(row[1]),
                notes=(row[0].notes if can_view_animals and can_view_health else None),
            )
            for row in recent_weight_rows
        ],
        recent_weights_total=recent_weights_total,
        insurance_expiring=insurance_expiring,
        insurance_expiring_total=insurance_expiring_total,
        advisory=(DashboardAdvisoryOut.model_validate(advisory) if advisory is not None else None),
        preview_limit=DASHBOARD_PREVIEW_LIMIT,
        recent_weights_limit=RECENT_WEIGHTS_LIMIT,
    )


@router.get("/reports")
async def reports(db: DbSession, farm: CurrentFarm, perms: REPORTS_PERM) -> ReportsOut:
    """Herd summary, breeding performance, mortality — all aggregated in SQL;
    only a 100-row purpose-specific cull preview is hydrated as ORM rows and
    its exact count is returned separately.

    The herd-summary block — per-bucket occupancy (the breeding-programme
    buckets among them) plus per-bucket mean live weights, the active total
    and the sex split — restate bucket-board / animal-register facts:
    ``avg_weight`` is an animals.view-derived aggregate and the occupancy it
    sits beside is what the bucket board gates. The dashboard endpoint
    withholds exactly these figures without ``animals.view``; returning them
    here would hand them straight back through the other endpoint, so the
    same None withheld convention applies.
    """

    # --- herd summary -------------------------------------------------------
    can_view_animals = "animals.view" in perms
    bucket_rows: list[BucketReportRow] | None = None
    total_active: int | None = None
    sex_counts: dict[str, int] | None = None
    if can_view_animals:
        defs = list(
            (
                await db.execute(select(BucketDefinition).order_by(BucketDefinition.sort_order))
            ).scalars()
        )
        # Latest weight record per animal (date, then id — same key as
        # Animal.latest_weight), falling back to birth_weight like the property.
        latest_weight = (
            select(WeightRecord.weight_kg)
            .where(WeightRecord.animal_id == Animal.id)
            .order_by(WeightRecord.date.desc(), WeightRecord.id.desc())
            # Scalar subquery must return at most one row per animal — without
            # the LIMIT, a second weight record raises
            # CardinalityViolationError (500).
            .limit(1)
            .correlate(Animal)
            .scalar_subquery()
        )
        # Project the correlated weight lookup once, then aggregate over that
        # column. Naming the same expression three times inside one aggregate
        # made PostgreSQL build a separate SubPlan per occurrence, running the
        # weight_records lookup three times for every active animal. avg()
        # already ignores NULLs, so the is_not(None) predicate was redundant
        # as well.
        weighted_animals = (
            select(
                Animal.current_bucket.label("bucket"),
                func.coalesce(latest_weight, Animal.birth_weight).label("effective_weight"),
            )
            .where(Animal.farm_id == farm.id, Animal.status == AnimalStatus.ACTIVE.value)
            .subquery()
        )
        bucket_stats = (
            await db.execute(
                select(
                    weighted_animals.c.bucket,
                    func.count(),
                    # avg over animals with a usable weight only (the old
                    # Python version skipped None and 0.0 weights).
                    func.avg(weighted_animals.c.effective_weight).filter(
                        weighted_animals.c.effective_weight != 0
                    ),
                ).group_by(weighted_animals.c.bucket)
            )
        ).all()
        per_bucket = {code: (int(count), avg) for code, count, avg in bucket_stats}
        bucket_rows = []
        for d in defs:
            count, avg = per_bucket.get(d.code, (0, None))
            bucket_rows.append(
                BucketReportRow(
                    name=d.name,
                    code=d.code,
                    count=count,
                    avg_weight=round(float(avg), 1) if avg is not None else None,
                )
            )
        total_active = sum(count for count, _ in per_bucket.values())
        sex_rows = (
            await db.execute(
                select(Animal.sex, func.count())
                .where(Animal.farm_id == farm.id, Animal.status == AnimalStatus.ACTIVE.value)
                .group_by(Animal.sex)
            )
        ).all()
        sex_counts = {"M": 0, "F": 0}
        for sex, count in sex_rows:
            sex_counts[str(sex)] = int(count)

    status_rows = (
        await db.execute(
            select(Animal.status, func.count())
            .where(Animal.farm_id == farm.id)
            .group_by(Animal.status)
            # Deterministic row order: the reports page renders these entries
            # in response order, and a bare GROUP BY does not specify one.
            .order_by(Animal.status)
        )
    ).all()
    status_counts = {str(status): int(count) for status, count in status_rows}

    # --- breeding performance ----------------------------------------------
    # Mirrors models.helpers.conception_rate — same predicates, same result.
    # breeding-01: only services the farm observed count toward conception;
    # a pregnancy recorded from an off-farm or estimated service is born
    # confirmed. total_records and the kidding/litter figures keep every row.
    herd_service = herd_recorded_service_clause()
    completed = and_(BreedingRecord.outcome.in_(sorted(ASSESSED_OUTCOMES)), herd_service)
    conceived = and_(BreedingRecord.outcome.in_(sorted(CONCEIVED_OUTCOMES)), herd_service)
    first_cycle = BreedingRecord.heat_cycle_number == 1
    (
        total_records,
        completed_count,
        conceived_count,
        fc_completed,
        fc_conceived,
    ) = (
        await db.execute(
            select(
                func.count(),
                func.count().filter(completed),
                func.count().filter(conceived),
                func.count().filter(completed, first_cycle),
                func.count().filter(conceived, first_cycle),
            ).where(BreedingRecord.farm_id == farm.id)
        )
    ).one()

    def _rate(num: int, den: int) -> float | None:
        return round(100.0 * num / den, 1) if den else None

    # Per-kidding alive counts (kiddings with zero kid entries still count).
    alive_counts = (
        select(
            KiddingRecord.id.label("kidding_id"),
            func.count(KidEntry.id).filter(KidEntry.status == KidStatus.ALIVE.value).label("alive"),
        )
        .outerjoin(KidEntry, KidEntry.kidding_record_id == KiddingRecord.id)
        .where(KiddingRecord.farm_id == farm.id)
        .group_by(KiddingRecord.id)
        .subquery()
    )
    kiddings_count, multi_kid, total_alive = (
        await db.execute(
            select(
                func.count(),
                func.count().filter(alive_counts.c.alive >= 2),
                func.coalesce(func.sum(alive_counts.c.alive), 0),
            ).select_from(alive_counts)
        )
    ).one()

    can_view_breeding = "breeding.view" in perms
    cull_candidates: list[Animal] = []
    # None (not 0) when withheld — see the dashboard endpoint's twin comment.
    cull_candidates_total: int | None = None
    if can_view_breeding:
        cull_candidates, cull_candidates_total = await _cull_preview(db, farm.id)

    # The rate fields below share cull_candidates' breeding.view gate: an
    # aggregate view is not a side door around field-level authorization
    # (module docstring), so a reports.view-only caller gets None here too —
    # indistinguishable on the wire from "not enough completed breedings yet".
    breeding_stats = BreedingStatsOut(
        total_records=total_records if can_view_breeding else None,
        conception_rate=_rate(conceived_count, completed_count) if can_view_breeding else None,
        first_cycle_rate=_rate(fc_conceived, fc_completed) if can_view_breeding else None,
        kiddings=kiddings_count if can_view_breeding else None,
        kids_per_kidding=(
            round(float(total_alive) / kiddings_count, 2)
            if kiddings_count and can_view_breeding
            else None
        ),
        twin_rate=_rate(multi_kid, kiddings_count) if can_view_breeding else None,
        cull_candidates=[_animal_identity_out(a) for a in cull_candidates],
        cull_candidates_total=cull_candidates_total,
        cull_candidates_limit=DASHBOARD_PREVIEW_LIMIT,
    )

    # --- mortality ------------------------------------------------------------
    month_col = func.to_char(Animal.status_date, "YYYY-MM")
    death_rows = (
        await db.execute(
            select(month_col, func.count())
            .where(
                Animal.farm_id == farm.id,
                Animal.status == AnimalStatus.DEAD.value,
                Animal.status_date.is_not(None),
            )
            .group_by(month_col)
        )
    ).all()
    deaths_by_month = sorted(
        ((str(month), int(count)) for month, count in death_rows), reverse=True
    )
    total_kids, stillborn = (
        await db.execute(
            select(
                func.count(KidEntry.id),
                func.count(KidEntry.id).filter(KidEntry.status == KidStatus.STILLBORN.value),
            )
            .join(KiddingRecord, KidEntry.kidding_record_id == KiddingRecord.id)
            .where(KiddingRecord.farm_id == farm.id)
        )
    ).one()

    can_view_health = "health.view" in perms
    # Same withheld-not-empty gate as breeding_stats above, keyed to
    # health.view — deaths and stillbirths are clinical outcomes.
    mortality = MortalityOut(
        total_deaths=status_counts.get(AnimalStatus.DEAD.value, 0) if can_view_health else None,
        deaths_by_month=deaths_by_month if can_view_health else [],
        total_kids_born=total_kids if can_view_health else None,
        stillborn=stillborn if can_view_health else None,
        stillborn_rate=_rate(stillborn, total_kids) if can_view_health else None,
    )

    return ReportsOut(
        bucket_rows=bucket_rows,
        total_active=total_active,
        sex_counts=sex_counts,
        # The withheld total_deaths above is literally status_counts[DEAD], so
        # returning the raw breakdown handed the same clinical figure straight
        # back to a caller without health.view. Apply the withheld convention
        # to the statuses that are clinical outcomes.
        status_counts=(
            {
                status: count
                for status, count in status_counts.items()
                if (can_view_health if status in _CLINICAL_OUTCOME_STATUSES else can_view_animals)
            }
        ),
        breeding=breeding_stats,
        mortality=mortality,
    )
