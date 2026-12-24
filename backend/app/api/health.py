"""Health: events log, record event (single animal / bucket / purchase
batch), per-animal vaccination schedule from seeded templates.

Port of v1 app/routers/health.py."""

from dataclasses import replace
from datetime import date, timedelta
from typing import Annotated, Any, NamedTuple, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import String, and_, exists, false, func, literal, or_, select
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.elements import ColumnElement

from ..audit import note_transient_security_signal
from ..deps import CurrentFarm, CurrentMembership, CurrentUser, DbSession, require_perm
from ..models import (
    MAX_WITHDRAWAL_DAYS,
    Animal,
    AnimalStatus,
    Bucket,
    Farm,
    HealthEvent,
    HealthEventType,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    MovementRestrictionAction,
    PurchaseBatch,
    Task,
    TaskCategory,
    TaskStatus,
    TickCheck,
    VaccineTemplate,
    live_health_event,
)
from ..models.medicine_reference import (
    ACARICIDES,
    DOSED_ON_MAX_LAG_DAYS,
    DOSING_EVENT_TYPES,
    FMD_BLEMISH_SALE_CAUTION_DAYS,
    FMD_PROGRAMME,
    NO_DOSE_EVENT_TYPES,
    ROUTINE_DRENCH_PAIRS,
    SUBSTANCE_EVENT_TYPES,
    TICK_CHECK_MIN_TICKS_BEFORE,
    TICK_COUNT_MAX,
    RoutinePair,
    gives_drench,
    recognized_substances,
)
from ..schemas.animals import BucketStr
from ..schemas.common import (
    COMMON_ERROR_RESPONSES,
    ET_REPEAT_REASON,
    MAX_INT32_ID,
    MAX_PAGE_OFFSET,
    PostgresText,
    lifecycle_conflict,
    stale_state_conflict,
    standing_quota,
)
from ..schemas.health import (
    DOSED_ON_RANGE_DETAIL,
    GIVEN_BEFORE_PURCHASE_DATE_DETAIL,
    MAX_BULK_BUCKET_TARGETS,
    MAX_BULK_HEALTH_TARGETS,
    SCHEDULE_COMPONENTS_NEED_DUTY_DETAIL,
    AdministrationRouteStr,
    AlreadyDosedOut,
    DrenchGapCheckOut,
    DrenchVaccineGapOut,
    EtDoseOut,
    EtRepeatCheckOut,
    HealthAnimalOptionListOut,
    HealthAnimalOptionOut,
    HealthBulkTargetIn,
    HealthBulkTargetPreviewOut,
    HealthEventIn,
    HealthEventListOut,
    HealthEventMutationOut,
    HealthEventOut,
    HealthEventProductOut,
    HealthEventTypeStr,
    HealthEventUnaskedOut,
    HealthEventVoidIn,
    HealthEventVoidOut,
    HealthEventVoidPreviewIn,
    HealthEventVoidPreviewOut,
    HealthPurchaseBatchOptionListOut,
    HealthPurchaseBatchOptionOut,
    HealthRepeatCheckIn,
    HealthRoundCombinedTargetOut,
    HealthRoundOut,
    HealthRoundTargetChangeIn,
    HealthRoundTargetOut,
    HealthVoidCatchUpOut,
    HealthVoidClosedDutyOut,
    MovementRestrictionActionOut,
    MovementRestrictionClearIn,
    MovementRestrictionHistoryOut,
    PregnancyNoteOut,
    RecentDoseOut,
    RoundAskOut,
    SameDayOtherProductOut,
    ScheduleOut,
    ScheduleRowOut,
    ScheduleTemplateListOut,
    ScheduleTemplateOut,
)
from ..schemas.medicines import (
    MedicineCautionOut,
    MedicineCheckIn,
    MedicineCheckOut,
    MedicineDoseOut,
    MedicineKindStr,
    MedicineNoteOut,
    MedicinePairOut,
    MedicineProductRefOut,
    MedicineRowHoldOut,
    MedicineWithdrawalOut,
    PrescriptionAskOut,
)
from ..schemas.summaries import AnimalIdentityOut
from ..schemas.tick_checks import (
    TickCheckAskOut,
    TickCheckAuditOut,
    TickCheckGoatOut,
    TickCheckListOut,
    TickCheckOut,
    TickCheckSummaryOut,
    TickDrugOut,
    TickFailureOut,
    TickIneligibleOut,
    TickPickableOut,
    TickRecheckIn,
    TickRecheckVoidIn,
)
from ..services import (
    IdempotencyKey,
    RequiredIdempotencyKey,
    canonical_target_for_task,
    complete_task,
    execute_idempotent,
    inferred_schedule_template,
    lock_manual_task_queue,
    preferred_template_for_target,
    programme_components_for_task,
    record_health_event,
    require_animal_event_chronology,
    require_farm_not_future,
    target_matches_programme,
    target_matches_template,
    vaccination_schedule_for_animal,
    validated_template,
)
from ..services.breeding import (
    add_et_repeat_vet_check,
    et_doses_near,
    pending_pre_kidding_task_ids,
    refresh_pre_kidding_et_clauses,
)
from ..services.health import (
    COMBINED_ROUND_TARGETS,
    COMBINED_TARGET_UNREADABLE_DETAIL,
    ET_REPEAT_WINDOW_DAYS,
    ET_TEMPLATE,
    ET_TEMPLATES,
    ROUND_TARGET_UNREADABLE_DETAIL,
    SCHEDULE_COMPONENTS_TARGET_DETAIL,
    SCHEDULE_COMPONENTS_TEMPLATE_DETAIL,
    SEEDED_PROGRAMMES,
    RowMedicine,
    canonical_treatment_programme,
    combined_product_components,
    confirmed_schedule_components,
    dose_gives_et,
    is_pre_kidding_booster_duty,
    is_void_catch_up_round,
    record_programme_names,
    record_programmes,
    round_component_parts,
    round_components_link,
    round_components_target,
    target_is_blank,
)
from ..services.health_rounds import (
    GapKind,
    PregnancyNote,
    PregnancyNoteKind,
    RoundAsk,
    add_round_coverage,
    batch_duties_asking,
    batch_duty_dose_templates,
    batch_duty_doses,
    batch_duty_programmes,
    credit_open_rounds,
    drench_vaccine_gaps,
    ensure_round_snapshot,
    gap_programmes_of,
    in_batch_quarantine_clause,
    is_herd_round,
    joins_released_batches,
    open_round_task_ids,
    other_rounds_asking,
    precredit_round_coverage,
    pregnancy_note_kinds,
    pregnancy_notes,
    recorded_components,
    require_round_targets,
    round_cohort_for_task,
    round_counts,
    round_eligibility_clause,
    round_is_complete,
    vaccine_record_gap_programmes,
)
from ..services.health_void import CatchUp, HealthVoidOutcome, UnaskedDose, void_health_events
from ..services.kidding import (
    close_answered_kidding_doses,
    kid_early_et_first_doses,
    pending_kidding_dose_task_ids,
    schedule_kid_early_et_booster,
)
from ..services.medicines import (
    ANTI_COCCIDIAL_TEMPLATE,
    PRESCRIPTION_MISSING_FLAG_DETAIL,
    MedicineInputs,
    PrescriptionFacts,
    PrescriptionOutcome,
    ProductDose,
    RowFacts,
    active_animals,
    add_prescription_review,
    apply_typed_withdrawal,
    caution_refusal,
    dose_lines,
    doses_from_lines,
    given_earlier,
    information_notes,
    latest_weights,
    medicine_cautions,
    prescription_needs,
    prescription_refusal,
    record_route,
    resolve_record_medicines,
    routine_pairs,
    row_facts,
    stored_cautions,
    unacknowledged,
    vaccine_credit_refusal,
)
from ..services.tick_checks import (
    TickAsk,
    TickFailure,
    check_audit,
    check_goat_rows,
    check_tasks,
    create_tick_check,
    farm_tick_failures,
    pickable_goats,
    recheck_window,
    record_tick_recheck,
    tick_check_ask,
    tick_drug_of,
    validate_tick_check,
    void_tick_recheck,
)
from ..services.young_stock import has_booster_round, next_due_short_gap_days
from ..utils import DEFAULT_BUSINESS_TIMEZONE, business_date, today, utcnow
from ._shared import sms_safe_text, visible_to, with_event_products

router = APIRouter(prefix="/api/health", tags=["health"], responses=COMMON_ERROR_RESPONSES)

VIEW = Annotated[set[str], Depends(require_perm("health.view"))]
MANAGE = Annotated[set[str], Depends(require_perm("health.manage"))]

HEALTH_LOOKUP_DEFAULT_LIMIT = 50
HEALTH_LOOKUP_MAX_LIMIT = 100
# health-05: how many matching animals an allow_partial herd-round preview
# counts for its "N of M still need it" label. A bound, not a cap on the
# round: past it the total is reported unknown and each set still records.
MAX_PARTIAL_PREVIEW_MATCH_COUNT = 10_000

# hfu-04: an explicit round addition of a purchase-batch animal still in
# quarantine (in_batch_quarantine_clause) needs quarantine_acknowledged. Its
# batch protocol gives deworming, PPR, ET+TT, Goat Pox and FMD, and the
# batch's release lists it in the open whole-herd rounds, so adding it by
# hand asks for a second live dose within days. Byte-pinned by the client,
# which then shows the confirmation box.
QUARANTINE_ROUND_ADDITION_DETAIL = (
    "A selected animal is in purchase-batch quarantine and its batch schedule gives its "
    "vaccines and deworming; add it only if the vet ordered this dose during quarantine "
    "(quarantine_acknowledged)"
)

# hfu-09: POST /api/health/events/{event_id}/void refusals. Fixed sentences:
# lib/server-error-phrases.ts PHRASES maps them byte-exact (the entry one
# cannot be reached from the client and falls back to the generic message).
HEALTH_ALREADY_VOIDED_DETAIL = "Health record is already voided"
HEALTH_VOID_OWNER_ONLY_DETAIL = "Only the farm owner can void this health record"
WITHDRAWAL_VOID_ACK_DETAIL = (
    "Voiding this record lifts a medicine withdrawal; confirm it to continue"
)
HEALTH_VOID_ENTRY_UNAVAILABLE_DETAIL = (
    "This record cannot be voided as a whole entry; void each animal's record"
)

# hfu-10: an unlinked pen write naming a product, for an animal that already
# has that product recorded for the same type and date, without
# same_day_repeat_acknowledged. The crew doses before recording, so a set
# recorded twice (two tablets, a stale review, a reopened dialog on an old
# client) would mean a second dose given or a wrong withdrawal on record.
# Byte-pinned by the client, which clears the review.
SAME_DAY_REPEAT_DETAIL = (
    "Some of these animals already have this product recorded for this date; review again"
)
# hfu-16: a VACCINE or DEWORMING next-due date closer to its dose than
# next_due_short_gap_days, without next_due_short_acknowledged. Since hfu-03 a
# lone dose's vet-set date is its booster date in the booster rounds, so a
# slip (30 Nov typed for 30 Dec) lists the animal for its booster days after
# the first dose, and the course then counts it primed. A pen record carries
# the date to up to 250 animals. Byte-pinned by the client, which then shows
# its confirmation box.
NEXT_DUE_SHORT_GAP_DETAIL = (
    "The next-due date is very close to the dose date; confirm that the vet set it"
)
# A bulk write needs the set its review presented. hfu-17: a linked batch
# protocol duty may present an empty one, when every quarantine animal of the
# batch already had the duty's vaccine (batch_duty_doses).
NON_EMPTY_SNAPSHOT_DETAIL = "Bulk health events require a non-empty reviewed target snapshot"
# hfu-17: that empty record closes the duty and writes no event, so nothing
# can carry a cost (it would book an expense for no dose) or a suspected
# scheduled disease (no animal to restrict).
NOTHING_LEFT_TO_RECORD_DETAIL = (
    "Every animal of this batch already had this dose: nothing new is recorded, "
    "so leave the cost and the suspected-disease box empty"
)
# hfu-10: a same-day repeat review leaves nobody out, so a later review of the
# pen would list the same first 250 again; it is one whole set of at most 250.
SAME_DAY_REPEAT_SCOPE_DETAIL = (
    f"A second dose the same day can be reviewed for at most {MAX_BULK_BUCKET_TARGETS} "
    "animals of a pen at once"
)


# health-fu-02: a pen treatment's sets are tracked by their date (hfu-10), so a
# set continued on another day, or a set whose product is typed another way,
# lists animals already dosed as "not yet recorded". A pen-set review reports
# the animals with the same type and product recorded within
# RECENT_DOSE_WINDOW_DAYS of its date, on either side (the date itself is
# hfu-10's same-day repeat), and the writer refuses them without
# recent_dose_acknowledged. Both sides, because a review dated before a dose
# already recorded (the client's "Use <date>" moves the date box back to a
# flagged dose's date; a set saved under yesterday after another tablet saved
# it under today) would otherwise list the animals dosed after its date as
# not yet recorded. This is a warning window for a set continued a few days
# late or early, NOT a clinical repeat interval: a course the vet orders days
# apart (an LA antibiotic every 3 days) falls inside it and is recorded with
# the box ticked.
RECENT_DOSE_WINDOW_DAYS = 7
# Byte-pinned by the client (serverErrors.recentDose), which clears the review
# so the next one shows the flagged animals and the box. "In the last 7 days"
# is the crew's case (the doses are behind today); the window itself is the
# 7 days either side of the event date.
RECENT_DOSE_DETAIL = (
    "Some of these animals already have this product recorded in the last "
    f"{RECENT_DOSE_WINDOW_DAYS} days; confirm the vet ordered a repeat"
)

# health-fu-03: a VACCINE record giving ET (Enterotoxaemia (ET), or the
# pre-kidding ET + TT) for an animal with an ET-giving dose dated within
# ET_REPEAT_WINDOW_DAYS of its date, before or after it, without
# et_repeat_acknowledged (the vet ordered another dose) or
# et_repeat_already_given (it was given without the vet's order: saved, and
# the vet gets a check duty per animal). A pregnant arrival's pre-kidding ET + TT and her
# batch's day-20 ET + Tetanus could both be given unmarked, days apart. Normal
# courses never come this close (the kids' ET booster is 18 or more days after
# the first dose, the pre-kidding booster is scheduled 15 after). A record of
# the pre-kidding booster duty after a first dose given a few days late, or
# after the batch dose given in its place, is the course's second dose and is
# saved (services/breeding.et_doses_near, ET_COURSE_BOOSTER_MIN_GAP_DAYS). The
# reviews, the one-animal check (et-repeat-check) and the pre-kidding duties'
# clause name the same doses before anyone doses. The refusal names
# every such animal (at most ET_REPEAT_LISTED, then how many more) with its
# dose date, and carries reason ET_REPEAT with {tags, dates, more}. Byte-pinned by the
# client's pattern; the ``{animals}`` part reads "B9-0001 on 2026-05-10,
# B9-0002 on 2026-05-11" and ends " and 3 more" past the bound.
ET_REPEAT_LISTED = 10
ET_REPEAT_DETAIL = (
    f"Already had an ET dose within {ET_REPEAT_WINDOW_DAYS} days of this date: {{animals}}. "
    "Record it again with et_repeat_acknowledged only if the vet ordered another dose"
)


def et_repeat_refusal(flagged: list[tuple[str, date]]) -> HTTPException:
    """The 409 for these animals' (tag, nearest ET dose date) pairs, in order."""
    listed = flagged[:ET_REPEAT_LISTED]
    more = len(flagged) - len(listed)
    animals = ", ".join(f"{tag} on {dose_day.isoformat()}" for tag, dose_day in listed)
    if more:
        animals = f"{animals} and {more} more"
    return lifecycle_conflict(
        detail=ET_REPEAT_DETAIL.format(animals=animals),
        reason=ET_REPEAT_REASON,
        params={
            "tags": [tag for tag, _day in listed],
            "dates": [dose_day.isoformat() for _tag, dose_day in listed],
            "more": more,
        },
    )


def _record_gives_et(
    template: VaccineTemplate | None,
    round_components: list[str],
    product_name: str,
    disease_target: str,
) -> bool:
    """health-fu-03: this VACCINE record gives ET. Its programmes (the round
    components it records, or its schedule template) name an ET programme;
    with neither, its product or target text names ET (dose_gives_et)."""
    programmes = set(round_components) | ({template.name} if template is not None else set())
    if programmes:
        return bool(programmes & ET_TEMPLATES)
    return dose_gives_et(
        template_name=None,
        schedule_template_name=None,
        product_name=product_name,
        disease_target=disease_target,
    )


def _note_out(note: PregnancyNote) -> PregnancyNoteOut:
    return PregnancyNoteOut(
        animal_id=note.animal_id,
        animal_tag=note.animal_tag,
        gestation_day=note.gestation_day,
        kind=note.kind,
        due_date=note.due_date,
    )


def _same_product(name: str) -> ColumnElement[bool]:
    """The recorded product is this one, ignoring case and surrounding spaces
    (both sides normalized in SQL, so one lower() decides). A fragment: the
    statement it joins applies the live filter (hfu-09)."""
    return func.lower(func.btrim(HealthEvent.product_name)) == func.lower(
        func.btrim(literal(name, String))
    )


async def _round_task(
    db: DbSession, farm: CurrentFarm, task_id: int, *, lock: bool = False
) -> Task:
    query = select(Task).where(Task.farm_id == farm.id, Task.id == task_id)
    if lock:
        query = query.with_for_update()
    task = (await db.execute(query)).scalar_one_or_none() if 1 <= task_id <= MAX_INT32_ID else None
    if task is None or not is_herd_round(task):
        raise HTTPException(status_code=404, detail="Herd health duty not found")
    return task


def _round_ask_out(ask: RoundAsk) -> RoundAskOut:
    return RoundAskOut(
        task_id=ask.task_id,
        title_key=ask.title_key,
        title_args=ask.title_args,
        title=ask.title,
        component=ask.component,
        kind=ask.kind,
        due_date=ask.due_date,
        combined=ask.combined,
    )


async def _round_out(
    db: DbSession, task: Task, *, limit: int = 100, offset: int = 0
) -> HealthRoundOut:
    round_ = await db.get(HealthRound, task.id)
    components = (
        round_.required_components
        if round_ is not None
        else list(programme_components_for_task(task))
    )
    total, excluded, covered, remaining = (
        await round_counts(db, round_) if round_ is not None else (0, 0, 0, 0)
    )
    # Non-members split by the round's own cohort rule, as of the farm's
    # business date: an animal the rule would declare today is a possible
    # addition; a purchase-batch animal in quarantine is left to its batch
    # protocol (health-02), and an eligible one the rule leaves to the
    # young-stock course (health-03: a kid below the round's first-dose age,
    # or due that dose in a kids' or booster round this month or next), and
    # both are only reported, so nobody doses them from a shared pen.
    farm = await db.get(Farm, task.farm_id)
    timezone_name = farm.timezone if farm is not None else DEFAULT_BUSINESS_TIMEZONE
    business_day = today(timezone_name)
    cohort = await round_cohort_for_task(db, task)
    left_to_course = cohort.left_to_course_clause(business_day, task_id=task.id)
    joins = (
        cohort.member_clause(business_day, task_id=task.id)
        if cohort.components
        else round_eligibility_clause(task.farm_id)
    )
    left_to_protocol: ColumnElement[bool] = in_batch_quarantine_clause()
    ran_for_the_herd = task.status in (TaskStatus.DONE.value, TaskStatus.VERIFIED.value)
    void_catch_up = is_void_catch_up_round(task)
    if void_catch_up:
        # hfu-09: a void catch-up asks only the animals it lists, quarantine
        # arrivals included; it leaves nobody to a batch protocol.
        left_to_protocol = false()
    elif task.status != TaskStatus.PENDING.value and round_ is not None:
        # A closed round left off the batches on the farm while it ran: a
        # DONE or VERIFIED round, those bought by the day it closed (hfu-13:
        # the release catches each of them up); a SKIPPED round, those
        # already in quarantine on its snapshot day. A batch bought since was
        # never on the farm for it.
        closed_day = business_date(
            task.completed_at
            if ran_for_the_herd and task.completed_at is not None
            else round_.snapshot_at,
            timezone_name,
        )
        left_to_protocol = and_(
            left_to_protocol,
            exists().where(
                PurchaseBatch.id == Animal.purchase_batch_id,
                PurchaseBatch.farm_id == Animal.farm_id,
                PurchaseBatch.date <= closed_day,
            ),
        )
    available, quarantine_animals, young_stock_animals = (
        await db.execute(
            select(
                func.count().filter(joins),
                func.count().filter(left_to_protocol),
                func.count().filter(left_to_course) if left_to_course is not None else literal(0),
            )
            .select_from(Animal)
            .where(
                Animal.farm_id == task.farm_id,
                Animal.status == AnimalStatus.ACTIVE.value,
                ~exists().where(
                    HealthRoundTarget.task_id == task.id, HealthRoundTarget.animal_id == Animal.id
                ),
            )
        )
    ).one()
    targets: list[HealthRoundTargetOut] = []
    if round_ is not None:
        rows = (
            await db.execute(
                select(HealthRoundTarget, Animal, HealthRoundExclusion)
                .join(Animal, Animal.id == HealthRoundTarget.animal_id)
                .outerjoin(
                    HealthRoundExclusion,
                    (HealthRoundExclusion.task_id == HealthRoundTarget.task_id)
                    & (HealthRoundExclusion.animal_id == HealthRoundTarget.animal_id),
                )
                .where(HealthRoundTarget.task_id == task.id)
                .order_by(HealthRoundTarget.animal_id)
                .limit(limit)
                .offset(offset)
            )
        ).all()
        coverage: dict[int, list[str]] = {}
        earlier: dict[int, list[str]] = {}
        if rows:
            for animal_id, component, before_joining in (
                await db.execute(
                    select(
                        HealthRoundCoverage.animal_id,
                        HealthRoundCoverage.component,
                        # A dose recorded before the animal joined the round
                        # can only be pre-credited evidence: round-linked
                        # events need the round (and its target) to exist.
                        HealthEvent.created_at < HealthRoundTarget.added_at,
                    )
                    .join(
                        HealthEvent,
                        (HealthEvent.id == HealthRoundCoverage.health_event_id)
                        & (HealthEvent.farm_id == HealthRoundCoverage.farm_id),
                    )
                    .join(
                        HealthRoundTarget,
                        (HealthRoundTarget.task_id == HealthRoundCoverage.task_id)
                        & (HealthRoundTarget.animal_id == HealthRoundCoverage.animal_id),
                    )
                    .where(
                        HealthRoundCoverage.task_id == task.id,
                        HealthRoundCoverage.animal_id.in_([row[0].animal_id for row in rows]),
                        # hfu-09: a void removes the coverage citing it; a
                        # voided record never marks a dose either way.
                        live_health_event(),
                    )
                )
            ).all():
                coverage.setdefault(animal_id, []).append(component)
                if before_joining:
                    earlier.setdefault(animal_id, []).append(component)
        # hfu-04: one statement for the page, never one per target. A closed
        # round asks nothing more, so only an open one marks its overlaps:
        # the other open rounds, then (hfu-17) the batch protocol duties of
        # the quarantine animals the vet ordered onto it.
        page_ids = [row[0].animal_id for row in rows]
        open_round = bool(rows) and task.status == TaskStatus.PENDING.value
        asks = await other_rounds_asking(db, round_, page_ids) if open_round else {}
        batch_asks = await batch_duties_asking(db, round_, page_ids) if open_round else {}
        # health-fu-03: an open herd round marks its pregnant does among the
        # targets it still asks for a dose here (not excluded), each by the
        # doses she still needs: below gestation day 45 today, on a deworming
        # round (no albendazole); her pre-kidding ET + TT pending within 14
        # days, on a round's ET (give one ET dose).
        note_kinds = pregnancy_note_kinds(components, batch_duty=False) if open_round else None
        notes_by_animal: dict[int, list[PregnancyNoteOut]] = {}
        if note_kinds:
            uncovered = {
                animal.id: [item for item in components if item not in coverage.get(animal.id, [])]
                for _target, animal, exclusion in rows
                if exclusion is None
            }
            for note in await pregnancy_notes(
                db,
                farm_id=task.farm_id,
                animals=[
                    (animal.id, animal.tag_number)
                    for _target, animal, _exclusion in rows
                    if uncovered.get(animal.id)
                ],
                kinds=note_kinds,
                on=business_day,
            ):
                if note.kind in pregnancy_note_kinds(uncovered[note.animal_id], batch_duty=False):
                    notes_by_animal.setdefault(note.animal_id, []).append(_note_out(note))
        for target, animal, exclusion in rows:
            targets.append(
                HealthRoundTargetOut(
                    animal_id=animal.id,
                    animal_tag=animal.tag_number,
                    animal_status=animal.status,
                    current_bucket=animal.current_bucket,
                    covered_components=sorted(coverage.get(animal.id, [])),
                    earlier_dose_components=sorted(earlier.get(animal.id, [])),
                    exclusion_reason=exclusion.reason if exclusion is not None else None,
                    excluded_by_id=exclusion.recorded_by_id if exclusion is not None else None,
                    excluded_at=exclusion.recorded_at if exclusion is not None else None,
                    inclusion_reason=target.inclusion_reason,
                    added_at=target.added_at,
                    also_asked_by=[
                        _round_ask_out(ask)
                        for ask in [*asks.get(animal.id, []), *batch_asks.get(animal.id, [])]
                    ],
                    pregnancy_notes=notes_by_animal.get(animal.id, []),
                )
            )
    return HealthRoundOut(
        task_id=task.id,
        task_status=task.status,
        initialized=round_ is not None,
        snapshot_at=round_.snapshot_at if round_ is not None else None,
        required_components=components,
        total_targets=total,
        excluded_targets=excluded,
        covered_targets=covered,
        remaining_units=remaining,
        available_additions=available,
        quarantine_animals=quarantine_animals,
        # A closed duty with no declared cohort (a legacy row, a round
        # skipped before it started) gives the release nothing to catch up,
        # and neither does a SKIPPED round (hfu-13: the herd sat it out too,
        # so it is never a catch-up source).
        quarantine_joins_on_release=joins_released_batches(task)
        and (task.status == TaskStatus.PENDING.value or (round_ is not None and ran_for_the_herd)),
        young_stock_animals=young_stock_animals,
        # The kids this round leaves to the course for their age get only the
        # course's programmes there (hfu-04: no HS before next May's round).
        young_stock_gap_components=(
            list(cohort.young_stock_gap) if left_to_course is not None else []
        ),
        young_stock_min_age_months=(cohort.min_age_months if left_to_course is not None else None),
        combined_targets=[
            HealthRoundCombinedTargetOut(target=combined, components=list(parts), template=parts[0])
            for combined, parts in COMBINED_ROUND_TARGETS.items()
            if all(part in components for part in parts)
        ],
        targets=targets,
        limit=limit,
        offset=offset,
    )


@router.get("/rounds/{task_id}")
async def health_round_progress(
    task_id: int,
    db: DbSession,
    farm: CurrentFarm,
    _perms: VIEW,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> HealthRoundOut:
    """Read-only progress; legacy completed duties have no invented cohort."""
    return await _round_out(db, await _round_task(db, farm, task_id), limit=limit, offset=offset)


async def _writable_round_task(
    db: DbSession,
    farm: CurrentFarm,
    task_id: int,
    user: CurrentUser,
    membership: CurrentMembership,
    perms: set[str],
) -> Task:
    task = await _round_task(db, farm, task_id, lock=True)
    if task.status != TaskStatus.PENDING.value:
        raise lifecycle_conflict(detail="Only a pending health round can change")
    # The duty board's rule (duties-03: a tasks.view_all holder may act on a
    # team duty, as the owner may).
    if not await visible_to(db, task, user, farm, membership, perms=perms, lock_assignee=True):
        raise HTTPException(status_code=403, detail="This duty is not assigned to you")
    return task


@router.post("/rounds/{task_id}/start")
async def start_health_round(
    task_id: int,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    membership: CurrentMembership,
    perms: MANAGE,
) -> HealthRoundOut:
    # Snapshot foreign keys take Animal KEY SHARE locks. Acquire them before
    # the Task, matching lifecycle writers, so another pen's status/event
    # mutation cannot hold Animal while waiting for our Task lock.
    await lock_manual_task_queue(db, farm)
    await db.execute(
        select(Animal.id)
        .where(Animal.farm_id == farm.id, Animal.status == AnimalStatus.ACTIVE.value)
        .order_by(Animal.id)
        .with_for_update(read=True, key_share=True)
    )
    task = await _writable_round_task(db, farm, task_id, user, membership, perms)
    if task.due_date > today(farm.timezone):
        # A snapshot declares today's cohort and pre-credits today's doses: a
        # round due later would declare it early. The same due-date fence as
        # an exclusion and linked treatment evidence (hfu-04).
        raise lifecycle_conflict(detail="This linked health duty is not due yet")
    try:
        # Pre-credit is measured from the farm's business date (the default).
        round_ = await ensure_round_snapshot(db, task)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if await round_is_complete(db, round_):
        # Every member already holds a qualifying recent dose (health-02):
        # the pre-credited evidence closes the duty; nobody dosed anyone.
        await complete_task(db, task, None)
    await db.commit()
    return await _round_out(db, task)


async def _change_round_targets(
    task_id: int,
    payload: HealthRoundTargetChangeIn,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    membership: CurrentMembership,
    perms: set[str],
    *,
    exclude: bool,
) -> HealthRoundOut:
    # Match the event and lifecycle writers' ANIMAL -> TASK order. A recurring
    # task can spawn a successor, so take the queue mutex before either lock.
    await lock_manual_task_queue(db, farm)
    animals = (
        (
            await db.execute(
                select(Animal)
                .where(Animal.farm_id == farm.id, Animal.id.in_(payload.animal_ids))
                .order_by(Animal.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if len(animals) != len(payload.animal_ids):
        raise HTTPException(status_code=404, detail="Round animal not found")
    task = await _writable_round_task(db, farm, task_id, user, membership, perms)
    round_ = await db.get(HealthRound, task.id)
    if exclude and task.due_date > today(farm.timezone):
        # An exclusion can itself finish the round. Apply the same due-date
        # fence as linked treatment evidence before changing its cohort.
        raise lifecycle_conflict(detail="This linked health duty is not due yet")
    if round_ is None:
        raise stale_state_conflict(detail="Start the herd round before changing targets")
    if not exclude and not payload.quarantine_acknowledged:
        # hfu-04: a purchase-batch animal still in quarantine (the locked
        # rows' twin of in_batch_quarantine_clause) gets deworming, PPR,
        # ET+TT, Goat Pox and FMD from its batch protocol, and the release
        # lists it in the open whole-herd rounds. Adding one by hand asks for
        # a second live dose within days, so it needs the vet's order. Checked
        # before any insert; an animal already listed is a replay, and an
        # inactive one gets its own refusal below.
        for animal in animals:
            if (
                animal.status == AnimalStatus.ACTIVE.value
                and animal.current_bucket == Bucket.QUARANTINE.value
                and animal.purchase_batch_id is not None
                and await db.get(HealthRoundTarget, (task.id, animal.id)) is None
            ):
                raise lifecycle_conflict(detail=QUARANTINE_ROUND_ADDITION_DETAIL)
    added_ids: list[int] = []
    for animal in animals:
        target = await db.get(HealthRoundTarget, (task.id, animal.id))
        if exclude:
            if target is None:
                raise stale_state_conflict(detail="Animal is not a declared round target")
            previous = await db.get(HealthRoundExclusion, (task.id, animal.id))
            if previous is not None:
                if previous.reason != payload.reason or previous.recorded_by_id != user.id:
                    raise stale_state_conflict(detail="Round exclusion is already recorded")
                continue
            db.add(
                HealthRoundExclusion(
                    farm_id=farm.id,
                    task_id=task.id,
                    animal_id=animal.id,
                    reason=payload.reason,
                    recorded_by_id=user.id,
                )
            )
        else:
            if animal.status != AnimalStatus.ACTIVE.value:
                raise lifecycle_conflict(detail="Only an active animal can join a round")
            if target is not None:
                if target.inclusion_reason == payload.reason and target.added_by_id == user.id:
                    continue
                raise stale_state_conflict(detail="Animal is already a round target")
            db.add(
                HealthRoundTarget(
                    farm_id=farm.id,
                    task_id=task.id,
                    animal_id=animal.id,
                    inclusion_reason=payload.reason,
                    added_by_id=user.id,
                )
            )
            added_ids.append(animal.id)
    await db.flush()
    if added_ids:
        # An explicit addition is credited exactly like a snapshot member
        # (health-02), as of the addition day: a released batch animal's
        # protocol PPR dose covers a PPR round; its lone protocol ET+TT, FMD
        # or Goat Pox dose covers that programme only until the dose's
        # booster date, after which the round's dose is the booster. HS and
        # CCPP, which the protocol never gives, are always still asked. A
        # young-stock round credits by the course's own rule (health-03):
        # any valid first dose in a first-dose round; in a booster round a
        # second valid dose, or a lone one whose booster date is more than
        # the round's one-week lead away (a booster round never asks
        # earlier than its own cohort would).
        await precredit_round_coverage(
            db,
            await round_cohort_for_task(db, task),
            round_,
            task.category,
            today(farm.timezone),
            credited_at=utcnow(),
            animal_ids=added_ids,
        )
    if exclude and await round_is_complete(db, round_):
        await complete_task(db, task, user)
    await db.commit()
    return await _round_out(db, task)


@router.post("/rounds/{task_id}/targets")
async def add_health_round_targets(
    task_id: int,
    payload: HealthRoundTargetChangeIn,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    membership: CurrentMembership,
    perms: MANAGE,
) -> HealthRoundOut:
    return await _change_round_targets(
        task_id, payload, db, farm, user, membership, perms, exclude=False
    )


@router.post("/rounds/{task_id}/exclusions")
async def exclude_health_round_targets(
    task_id: int,
    payload: HealthRoundTargetChangeIn,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    membership: CurrentMembership,
    perms: MANAGE,
) -> HealthRoundOut:
    return await _change_round_targets(
        task_id, payload, db, farm, user, membership, perms, exclude=True
    )


def _float(value: object) -> float | None:
    return float(value) if value is not None else None  # type: ignore[arg-type]


def product_link_out(
    product_id: int, name: str, position: int, given: bool, dose: ProductDose | None
) -> HealthEventProductOut:
    """A record's product link with its stored dose basis (medicine-fu-01)."""
    return HealthEventProductOut(
        product_id=product_id,
        name=name,
        position=position,
        given=given,
        dose_weight_kg=_float(dose.weight_kg) if dose else None,
        dose_weight_on=dose.weight_on if dose else None,
        dose_band_kg=_float(dose.band_kg) if dose else None,
        dose_mg_per_kg=_float(dose.mg_per_kg) if dose else None,
        dose_mg=_float(dose.mg) if dose else None,
        dose_ml=_float(dose.ml) if dose else None,
        dose_dilute=dose.dilute if dose else None,
    )


def tick_drug_out(failures: dict[str, TickFailure]) -> TickDrugOut:
    """The farm's tick drug and the failures that set it (medicine-fu-01)."""
    return TickDrugOut(
        drug=tick_drug_of(failures),
        failures=[
            TickFailureOut(
                cls=item.cls, substance=item.substance, on=item.on, check_id=item.check_id
            )
            for item in failures.values()
        ],
    )


def _tick_ask_out(ask: TickAsk) -> TickCheckAskOut:
    return TickCheckAskOut(
        asked=ask.asked,
        reason=cast("Any", ask.reason),
        existing_check_id=ask.existing_check_id,
        treated_on=ask.treated_on,
        recheck_from=ask.recheck_from,
        recheck_to=ask.recheck_to,
        substances=list(ask.substances),
        classes=list(ask.classes),
        count_goats=ask.count_goats,
        max_ticks=TICK_COUNT_MAX,
        min_ticks_before=TICK_CHECK_MIN_TICKS_BEFORE,
        eligible_animal_ids=list(ask.eligible_animal_ids),
        ineligible=[
            TickIneligibleOut(animal_id=animal_id, why=cast("Any", why))
            for animal_id, why in ask.ineligible
        ],
    )


def _event_out(event: HealthEvent) -> HealthEventOut:
    """Out model + animal tag. `animal` must be selectinloaded (async
    forbids lazy loads)."""
    out = HealthEventOut.model_validate(event)
    out.animal_tag = event.animal.tag_number if event.animal else None
    return out


def _escaped_contains(raw: str) -> str:
    """Literal, case-insensitive SQL substring pattern (no wildcard injection)."""
    escaped = raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@router.get("/schedule-templates")
async def schedule_templates(
    db: DbSession,
    farm: CurrentFarm,
    _perms: VIEW,
) -> ScheduleTemplateListOut:
    """The seeded programme items a health event may cite.

    ``validated_template`` accepts ONLY an exact ``vaccine_templates.name`` for
    a VACCINE/DEWORMING event, and ``next_due_date`` requires a schedule name —
    so without this list the recording form was a free-text box whose every
    value 422s unless the operator already knew one of the seeded names.
    Fixed global reference data, scoped to the farm's species; the farm
    dependency keeps it behind the same tenant auth as the rest of the module.
    """
    rows = (await db.execute(select(VaccineTemplate).order_by(VaccineTemplate.name))).scalars()
    return ScheduleTemplateListOut(
        templates=[
            ScheduleTemplateOut(
                id=row.id,
                name=row.name,
                timing_note=row.timing_note,
                # validated_template's rule (health-07): the template's own
                # event type, DEWORMING for deworming, TREATMENT for the
                # anti-coccidial drench, VACCINE for every vaccine
                # (ck_vaccine_templates_event_type bounds the column).
                event_type=cast(HealthEventTypeStr, row.event_type),
                next_due_short_gap_days=next_due_short_gap_days(row.booster_weeks),
                booster_round=has_booster_round(
                    row.name, row.first_dose_age_months, row.booster_weeks
                ),
            )
            for row in rows
        ]
    )


@router.get("/animals")
async def health_animal_options(
    db: DbSession,
    farm: CurrentFarm,
    _perms: VIEW,
    q: Annotated[PostgresText | None, Query(max_length=60)] = None,
    limit: Annotated[int, Query(ge=1, le=HEALTH_LOOKUP_MAX_LIMIT)] = (HEALTH_LOOKUP_DEFAULT_LIMIT),
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> HealthAnimalOptionListOut:
    """Farm-local active-animal summaries for health schedules and events.

    A numeric query can resolve a selected animal without requiring full-profile
    access. ``#123`` matches only id 123; bare ``123`` matches either that id or a
    tag/name substring. Purchase search also matches numeric batch ids; herd
    register search matches tag/name substrings only."""
    stmt = select(Animal).where(
        Animal.farm_id == farm.id,
        Animal.status == AnimalStatus.ACTIVE.value,
    )
    if q and q.strip():
        raw = q.strip()
        numeric = raw.removeprefix("#")
        explicit_id = raw.startswith("#") and numeric.isascii() and numeric.isdigit()
        if explicit_id:
            stmt = stmt.where(
                Animal.id == int(numeric) if int(numeric) <= MAX_INT32_ID else false()
            )
        else:
            pattern = _escaped_contains(raw)
            matches: list[ColumnElement[bool]] = [
                Animal.tag_number.ilike(pattern, escape="\\"),
                Animal.name.ilike(pattern, escape="\\"),
            ]
            if numeric.isascii() and numeric.isdigit() and int(numeric) <= MAX_INT32_ID:
                matches.append(Animal.id == int(numeric))
            stmt = stmt.where(or_(*matches))

    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    result = await db.execute(
        stmt.order_by(Animal.current_bucket, Animal.tag_number, Animal.id)
        .offset(offset)
        .limit(limit)
    )
    return HealthAnimalOptionListOut(
        animals=[
            HealthAnimalOptionOut(
                id=animal.id,
                tag_number=animal.tag_number,
                name=animal.name,
                # CHECK-constrained to the Bucket vocabulary.
                current_bucket=cast(BucketStr, animal.current_bucket),
                movement_restricted=bool(
                    animal.movement_restricted or animal.suspected_scheduled_disease
                ),
                restriction_version=animal.restriction_version,
                # The python twin of in_batch_quarantine_clause (hfu-04).
                in_batch_quarantine=(
                    animal.current_bucket == Bucket.QUARANTINE.value
                    and animal.purchase_batch_id is not None
                ),
                purchase_date=animal.purchase_date,
            )
            for animal in result.scalars()
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/purchase-batches")
async def health_purchase_batch_options(
    db: DbSession,
    farm: CurrentFarm,
    _perms: MANAGE,
    q: Annotated[PostgresText | None, Query(max_length=20)] = None,
    limit: Annotated[int, Query(ge=1, le=HEALTH_LOOKUP_MAX_LIMIT)] = (HEALTH_LOOKUP_DEFAULT_LIMIT),
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> HealthPurchaseBatchOptionListOut:
    """Opaque targetable batch ids without exposing the purchase ledger.

    Only the id needed by the health write and the current quarantine target
    count are returned. Supplier, purchase date, original count and price are
    procurement data and require ``purchases.view``. Search is deliberately
    exact-id-only so a health-only role cannot probe supplier names.
    """
    filters = [
        Animal.farm_id == farm.id,
        Animal.purchase_batch_id.is_not(None),
        Animal.status == AnimalStatus.ACTIVE.value,
        Animal.current_bucket == Bucket.QUARANTINE.value,
    ]
    if q and q.strip():
        raw = q.strip()
        numeric = raw.removeprefix("#")
        if numeric.isascii() and numeric.isdigit() and int(numeric) <= MAX_INT32_ID:
            filters.append(Animal.purchase_batch_id == int(numeric))
        else:
            filters.append(false())

    # Start at the small, live target set rather than scanning every historical
    # purchase and evaluating a correlated animal count for each.  The parent
    # join is retained as tenant-defense-in-depth even though composite FKs
    # also enforce the same farm ownership at the database boundary.
    targetable_batches = (
        select(
            Animal.purchase_batch_id.label("id"),
            func.count(Animal.id).label("active_quarantine_animal_count"),
        )
        .join(
            PurchaseBatch,
            (PurchaseBatch.id == Animal.purchase_batch_id) & (PurchaseBatch.farm_id == farm.id),
        )
        .where(*filters)
        .group_by(Animal.purchase_batch_id)
        .subquery()
    )
    total = (await db.execute(select(func.count()).select_from(targetable_batches))).scalar_one()
    result = await db.execute(
        select(
            targetable_batches.c.id,
            targetable_batches.c.active_quarantine_animal_count,
        )
        .order_by(targetable_batches.c.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return HealthPurchaseBatchOptionListOut(
        batches=[
            HealthPurchaseBatchOptionOut(
                id=batch_id,
                active_quarantine_animal_count=active_quarantine_animal_count,
            )
            for batch_id, active_quarantine_animal_count in result.all()
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/restrictions/{animal_id}")
async def movement_restriction_history(
    animal_id: int,
    db: DbSession,
    farm: CurrentFarm,
    _perms: VIEW,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> MovementRestrictionHistoryOut:
    animal = (
        (
            await db.execute(
                select(Animal).where(Animal.id == animal_id, Animal.farm_id == farm.id)
            )
        ).scalar_one_or_none()
        if 1 <= animal_id <= MAX_INT32_ID
        else None
    )
    if animal is None:
        raise HTTPException(status_code=404, detail="Animal not found")
    action_filter = (
        MovementRestrictionAction.farm_id == farm.id,
        MovementRestrictionAction.animal_id == animal.id,
    )
    total = (
        await db.execute(
            select(func.count()).select_from(MovementRestrictionAction).where(*action_filter)
        )
    ).scalar_one()
    actions = list(
        (
            await db.execute(
                select(MovementRestrictionAction)
                .where(*action_filter)
                .order_by(
                    MovementRestrictionAction.acted_at.desc(),
                    MovementRestrictionAction.id.desc(),
                )
                .offset(offset)
                .limit(limit)
            )
        ).scalars()
    )
    return MovementRestrictionHistoryOut(
        animal_id=animal.id,
        restriction_version=animal.restriction_version,
        active=bool(animal.movement_restricted or animal.suspected_scheduled_disease),
        actions=[MovementRestrictionActionOut.model_validate(action) for action in actions],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("/restrictions/{animal_id}/clear", status_code=204)
async def clear_movement_restriction(
    animal_id: int,
    payload: MovementRestrictionClearIn,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: MANAGE,
) -> None:
    """Record a factual authority/veterinary clearance and release a hold.

    This does not diagnose or treat an animal. It only makes a previously
    recorded operational restriction reversible through an attributed,
    referenced action instead of a database edit.
    """
    # User deletion is a tombstone: the attributed actor row persists, so no
    # cross-domain User lock is needed before the animal episode lock.
    animal = (
        (
            await db.execute(
                select(Animal)
                .where(Animal.id == animal_id, Animal.farm_id == farm.id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if 1 <= animal_id <= MAX_INT32_ID
        else None
    )
    if animal is None or animal.farm_id != farm.id:
        raise HTTPException(status_code=404, detail="Animal not found")
    if animal.restriction_version != payload.expected_restriction_version:
        raise lifecycle_conflict(
            detail="Movement restriction was superseded; refresh the current episode",
        )
    if not animal.movement_restricted and not animal.suspected_scheduled_disease:
        raise lifecycle_conflict(detail="Animal has no active movement restriction")
    if animal.suspected_scheduled_disease:
        # Two-person rule for statutory holds (mirroring duty verification,
        # with the same owner exemption): the worker who recorded the
        # suspicion cannot also supply the clearance reference that releases
        # it. The episode's PLACED action is the durable attribution; a
        # missing row (manual DB damage only) fails open to the route's
        # normal permission gate rather than freezing the hold forever.
        placed_by_id = (
            await db.execute(
                select(MovementRestrictionAction.acted_by_id)
                .where(
                    MovementRestrictionAction.farm_id == farm.id,
                    MovementRestrictionAction.animal_id == animal.id,
                    MovementRestrictionAction.restriction_version == animal.restriction_version,
                    MovementRestrictionAction.action == "PLACED",
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if placed_by_id == user.id and farm.owner_id != user.id:
            raise lifecycle_conflict(
                detail="Someone else must clear this scheduled-disease hold",
            )
    cleared_at = utcnow()
    db.add(
        MovementRestrictionAction(
            farm_id=farm.id,
            animal_id=animal.id,
            restriction_version=animal.restriction_version,
            action="CLEARED",
            acted_at=cleared_at,
            acted_by_id=user.id,
            action_reference=payload.clearance_reference,
            disease_target=animal.suspected_disease,
            health_event_id=None,
        )
    )
    animal.restriction_cleared_at = cleared_at
    animal.restriction_cleared_by_id = user.id
    animal.restriction_clearance_reference = payload.clearance_reference
    animal.movement_restricted = False
    animal.suspected_scheduled_disease = False
    animal.restriction_reason = None
    # Like restriction_reason, these columns describe the CURRENT episode
    # only; leaving them set would present a cleared animal as still under an
    # active suspicion already reported to the authority. The historical fact
    # is not lost — it stays on the HealthEvent that recorded the suspicion
    # (cited by the PLACED action via health_event_id) and on the CLEARED
    # action's disease_target captured above.
    animal.suspected_disease = None
    # ...but that is only true when a HealthEvent actually recorded it. The mortality path (POST
    # /api/animals/{id}/status with suspected_scheduled_disease) places the hold with
    # health_event_id=None and writes no HealthEvent at all, so the animal column is the ONLY copy
    # of a statutorily mandated notification date. Nulling it there destroyed the record
    # irrecoverably, health events being immutable. The probe must be scoped to THIS episode's
    # PLACED action: an animal-lifetime probe ("any HealthEvent ever notified") let an earlier,
    # event-backed episode satisfy the guard and destroy a later mortality episode's only copy.
    placed_health_event_id = (
        await db.execute(
            select(MovementRestrictionAction.health_event_id)
            .where(
                MovementRestrictionAction.farm_id == farm.id,
                MovementRestrictionAction.animal_id == animal.id,
                MovementRestrictionAction.restriction_version == animal.restriction_version,
                MovementRestrictionAction.action == "PLACED",
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    # A history read (hfu-09): a voided suspicion keeps its notification date
    # on the record, which stays in the log, so it is read voided or not.
    notification_is_recorded_elsewhere = (
        placed_health_event_id is not None
        and (
            await db.execute(
                select(HealthEvent.id).where(
                    HealthEvent.farm_id == farm.id,
                    HealthEvent.id == placed_health_event_id,
                    HealthEvent.authority_notified_at.is_not(None),
                )
            )
        ).scalar_one_or_none()
        is not None
    )
    if notification_is_recorded_elsewhere:
        animal.authority_notified_at = None
    await db.commit()


@router.get("/events")
async def list_events(
    db: DbSession,
    farm: CurrentFarm,
    perms: VIEW,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> HealthEventListOut:
    """A requested page of health events, newest first, with its full count.

    A history read (hfu-09): voided records stay in the log and in ``total``,
    marked by ``voided_at`` and ``void_reason``.
    """
    where = HealthEvent.farm_id == farm.id
    total = (
        await db.execute(select(func.count()).select_from(HealthEvent).where(where))
    ).scalar_one()
    result = await db.execute(
        select(HealthEvent)
        .options(selectinload(HealthEvent.animal))
        .where(where)
        .order_by(HealthEvent.date.desc(), HealthEvent.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return HealthEventListOut(
        events=await with_event_products(db, farm.id, [_event_out(e) for e in result.scalars()]),
        total=total,
        limit=limit,
        offset=offset,
    )


class _BulkTargetSnapshot(NamedTuple):
    ids: list[int]
    identities: list[AnimalIdentityOut]
    ages: list[int | None]
    # health-05: only an allow_partial review (a herd round's, or hfu-10's
    # unlinked pen review with repeat_check) sets these.
    has_more: bool
    matching_count: int | None
    # hfu-04: a herd-round preview's other open rounds per target (aligned
    # with ids); empty for any other review.
    also_asked_by: list[list[RoundAskOut]]
    # hfu-10: the pen's animals left out as already recorded (repeat_check).
    already_recorded_count: int | None = 0
    # hfu-17: a linked batch duty's animals that already had its vaccine.
    already_dosed: tuple[AlreadyDosedOut, ...] = ()
    # health-fu-02: a pen-set review's animals with this product recorded in
    # the days around its date, or another product recorded on it.
    recent_doses: tuple[RecentDoseOut, ...] = ()
    same_day_other_products: tuple[SameDayOtherProductOut, ...] = ()
    # health-fu-03: a batch duty's or a herd deworming or ET round's listed
    # pregnant does, and what to watch.
    pregnancy_notes: tuple[PregnancyNoteOut, ...] = ()
    # health-fu-03: listed animals with an ET dose within 14 days of the
    # record's date, when the record gives ET.
    recent_et_doses: tuple[EtDoseOut, ...] = ()
    # health-08-worm-checks (H08-GAP): listed animals with a drench and a
    # PPR, Goat Pox, FMD, HS or CCPP dose less than 7 days apart.
    drench_vaccine_gaps: tuple[DrenchVaccineGapOut, ...] = ()


async def nearest_et_doses(
    db: DbSession,
    farm_id: int,
    animals: list[Animal],
    on: date,
    *,
    course_booster_due: date | None = None,
) -> list[tuple[Animal, date]]:
    """health-fu-03: each of these animals with an ET-giving dose within
    ET_REPEAT_WINDOW_DAYS of ``on``, and that dose, in the given order
    (services/breeding.et_doses_near, with its pre-kidding booster course
    rule). One statement."""
    near = await et_doses_near(
        db,
        farm_id,
        [animal.id for animal in animals],
        on,
        course_booster_due=course_booster_due,
    )
    return [(animal, near[animal.id]) for animal in animals if animal.id in near]


def _recent_dose_clause(
    farm_id: int, animal_ids: list[int], event_type: str, on: date, product_name: str
) -> ColumnElement[bool]:
    """health-fu-02: an event of this type and product (_same_product) for one
    of these animals, dated within RECENT_DOSE_WINDOW_DAYS of `on`, before or
    after it (`on` itself is hfu-10's same-day repeat). After it too: a review
    or write dated before a dose already recorded must not list or record
    that animal again."""
    window = timedelta(days=RECENT_DOSE_WINDOW_DAYS)
    return and_(
        HealthEvent.farm_id == farm_id,
        HealthEvent.animal_id.in_(animal_ids),
        HealthEvent.type == event_type,
        HealthEvent.date >= on - window,
        HealthEvent.date <= on + window,
        HealthEvent.date != on,
        _same_product(product_name),
        # hfu-09: a voided record was never given.
        live_health_event(),
    )


async def _pen_set_dose_report(
    db: DbSession,
    farm_id: int,
    animal_ids: list[int],
    *,
    event_type: str,
    on: date,
    product_name: str,
) -> tuple[tuple[RecentDoseOut, ...], tuple[SameDayOtherProductOut, ...]]:
    """health-fu-02: for a pen-set review's listed animals (at most one set),
    each one's latest dose of this type and product in the window around `on`
    (_recent_dose_clause, so it may be after `on`), and the other named
    products of this type recorded on `on` (once per animal and product,
    matched like _same_product). One statement."""
    if not animal_ids:
        return (), ()
    named = func.btrim(func.coalesce(HealthEvent.product_name, "")) != ""
    rows = (
        await db.execute(
            select(HealthEvent.animal_id, HealthEvent.date, HealthEvent.product_name)
            .where(
                # hfu-09: live records only, on both branches.
                live_health_event(),
                or_(
                    _recent_dose_clause(farm_id, animal_ids, event_type, on, product_name),
                    and_(
                        HealthEvent.farm_id == farm_id,
                        HealthEvent.animal_id.in_(animal_ids),
                        HealthEvent.type == event_type,
                        HealthEvent.date == on,
                        named,
                        ~_same_product(product_name),
                    ),
                ),
            )
            .order_by(HealthEvent.animal_id, HealthEvent.date.desc(), HealthEvent.id.desc())
        )
    ).all()
    recent: dict[int, RecentDoseOut] = {}
    others: dict[tuple[int, str], SameDayOtherProductOut] = {}
    for animal_id, dose_date, dose_product in rows:
        if animal_id is None or dose_product is None:
            continue
        if dose_date != on:
            # Rows come newest first per animal: the first is its latest.
            recent.setdefault(
                animal_id,
                RecentDoseOut(animal_id=animal_id, date=dose_date, product_name=dose_product),
            )
        else:
            others.setdefault(
                (animal_id, dose_product.strip().lower()),
                SameDayOtherProductOut(animal_id=animal_id, product_name=dose_product),
            )
    return tuple(recent.values()), tuple(others.values())


async def _repeat_product(
    db: DbSession, farm_id: int, repeat: HealthRepeatCheckIn
) -> tuple[str, tuple[str, ...], str]:
    """The product name a pen set is tracked by, the substances it gives and
    the target its vaccines fill: the registered products' canonical name,
    ingredients and (a vaccination's) programmes, read through the
    resolver, whose refusals (a product of another kind, a deworming that
    gives no dewormer) answer the review as they would the write
    (medicine-register); or the typed name, what it names and no target."""
    if repeat.product_ids is None:
        name = repeat.product_name or ""
        return name, recognized_substances(name), ""
    resolved = await resolve_record_medicines(
        db,
        farm_id,
        MedicineInputs(
            event_type=repeat.type, scope="bucket", product_ids=tuple(repeat.product_ids)
        ),
        [],
    )
    return resolved.product_name, resolved.row_substances(None), resolved.disease_target


async def _bulk_target_snapshot(
    db: DbSession,
    farm_id: int,
    target: HealthBulkTargetIn,
    *,
    # Required: the old `or today()` fallback evaluated the deployment-default timezone, not the
    # farm's business calendar — the same fix bucket_transition_error's reference_date got. The only
    # caller passes today(farm.timezone).
    reference_date: date,
) -> _BulkTargetSnapshot:
    target_limit = MAX_BULK_BUCKET_TARGETS if target.scope == "bucket" else MAX_BULK_HEALTH_TARGETS
    # health-fu-03: the day the record will carry (a linked duty's review may
    # name it; the schema allows no later day than today). The batch duty's
    # doses are read up to it, as the record route reads them, and the
    # pregnancy marks are read on it.
    dose_day = (
        min(reference_date, target.event_date) if target.event_date is not None else reference_date
    )
    # health-05: a started herd round's preview may return its pen in sets.
    partial = False
    # hfu-04: the herd round under review, whose overlaps each row reports.
    herd_round: HealthRound | None = None
    # hfu-09: the round components the reviewed record covers (one, or both
    # halves of a combined ET + Tetanus vial on a round asking both).
    round_parts: tuple[str, ...] = ()
    # hfu-17: the batch protocol duty under review.
    batch_duty: Task | None = None
    filters: list[ColumnElement[bool]] = [
        Animal.farm_id == farm_id,
        Animal.status == AnimalStatus.ACTIVE.value,
    ]
    if target.scope == "bucket":
        filters.append(Animal.current_bucket == target.bucket)
    else:
        # BoundedId admits ids up to 2**62 but purchase_batch_id is an int4
        # column: comparing an impossible id in SQL would make asyncpg raise a
        # DataError (500). Same ceiling guard as the writer's batch lookup —
        # such an id can never exist, so it simply matches no animals (400).
        filters.append(
            Animal.purchase_batch_id == target.purchase_batch_id
            if target.purchase_batch_id is not None and target.purchase_batch_id <= MAX_INT32_ID
            else false()
        )
        # Batch scope always means the batch's ACTIVE QUARANTINE animals — the
        # exact set /purchase-batches advertises as the selectable count and
        # the set the writer's stability check accepts — for linked and
        # unlinked writes alike, so a reviewed preview can be submitted
        # unchanged.
        filters.append(Animal.current_bucket == Bucket.QUARANTINE.value)
    if target.task_id is not None:
        if target.task_id > MAX_INT32_ID:
            raise lifecycle_conflict(detail="Linked health task is unavailable")
        task = (
            await db.execute(
                select(Task).where(
                    Task.id == target.task_id,
                    Task.farm_id == farm_id,
                    Task.status == TaskStatus.PENDING.value,
                    Task.category.in_((TaskCategory.VACCINE.value, TaskCategory.DEWORMING.value)),
                )
            )
        ).scalar_one_or_none()
        if task is None:
            raise lifecycle_conflict(detail="Linked health task is not pending or compatible")
        if is_herd_round(task):
            round_ = await db.get(HealthRound, task.id)
            if round_ is None:
                raise stale_state_conflict(detail="Start the herd round before reviewing targets")
            parts = round_component_parts(round_.required_components, target.round_component)
            if parts is None:
                raise HTTPException(status_code=422, detail="Select a required round component")
            round_parts = parts
            filters.extend(
                [
                    exists().where(
                        HealthRoundTarget.task_id == task.id,
                        HealthRoundTarget.animal_id == Animal.id,
                    ),
                    ~exists().where(
                        HealthRoundExclusion.task_id == task.id,
                        HealthRoundExclusion.animal_id == Animal.id,
                    ),
                    # A combined vial is listed only for animals that still
                    # lack every component it gives (the writer refuses a
                    # partly covered one, require_round_targets).
                    *(
                        ~exists().where(
                            HealthRoundCoverage.task_id == task.id,
                            HealthRoundCoverage.animal_id == Animal.id,
                            HealthRoundCoverage.component == part,
                        )
                        for part in parts
                    ),
                ]
            )
            # Every set is a valid reviewed subset: the writer accepts any
            # non-excluded, uncovered round targets (require_round_targets),
            # and the animals it records drop out of the next preview.
            partial = target.allow_partial
            herd_round = round_
        elif target.scope != "batch" or task.purchase_batch_id != target.purchase_batch_id:
            raise HTTPException(
                status_code=422, detail="Health preview scope must match the linked batch"
            )
        elif target.round_component is not None:
            raise HTTPException(status_code=422, detail="Round component requires a herd duty")
        elif target.allow_partial:
            # A batch protocol duty covers its whole quarantine set at once
            # (_lock_event_targets compares the exact ids), so a part of it
            # could never be recorded.
            raise HTTPException(
                status_code=422, detail="Partial review applies only to a herd round"
            )
        else:
            batch_duty = task
    # hfu-17: the batch's quarantine animals that already had this duty's
    # vaccine since arrival (a dose the vet ordered through a herd round). A
    # single-programme duty leaves them out, exactly as its writer expects;
    # the ET + Tetanus duty lists them for its tetanus and marks them.
    already_dosed: tuple[AlreadyDosedOut, ...] = ()
    note_kinds: frozenset[PregnancyNoteKind] = frozenset()
    if batch_duty is not None and batch_duty.purchase_batch_id is not None:
        templates, combined = batch_duty_programmes(batch_duty.title, batch_duty.category)
        note_kinds = pregnancy_note_kinds(templates, batch_duty=True)
        doses = await batch_duty_doses(
            db,
            farm_id=farm_id,
            purchase_batch_id=batch_duty.purchase_batch_id,
            # health-fu-03: the ET + Tetanus duty also reports a pregnant
            # arrival's pre-kidding ET + TT, kept and marked like a herd ET dose.
            templates=batch_duty_dose_templates(templates, combined),
            # health-fu-03: up to the record's date, never a dose after it.
            review_day=dose_day,
        )
        already_dosed = tuple(
            AlreadyDosedOut(
                animal_id=dose.animal_id,
                animal_tag=dose.animal_tag,
                component=dose.component,
                date=dose.date,
                left_out=not combined,
            )
            for dose in doses
        )
        if doses and not combined:
            filters.append(Animal.id.not_in(sorted({dose.animal_id for dose in doses})))
    # hfu-10: the animals left out as already recorded (repeat_check only).
    already_recorded_count: int | None = 0
    repeat = target.repeat_check
    # medicine-register: a review of a set given registered products tracks
    # it by their canonical name, whatever order they were picked in; the
    # drench test reads its substances (a typed name's recognised ones), and
    # the ET and drench-gap readers a picked vaccine's programmes (the
    # target they fill, as the write fills it).
    repeat_name = ""
    repeat_substances: tuple[str, ...] = ()
    repeat_target = ""
    if repeat is not None:
        repeat_name, repeat_substances, repeat_target = await _repeat_product(db, farm_id, repeat)
    if repeat is not None:
        # An unlinked bucket review (the schema refuses any other). Its sets
        # are tracked by the event they record, as a round's are by its
        # coverage: an animal with this product recorded for this type and
        # date drops out, so a reopened dialog never lists set 1 again.
        recorded_same_day = exists().where(
            HealthEvent.farm_id == farm_id,
            HealthEvent.animal_id == Animal.id,
            HealthEvent.type == repeat.type,
            HealthEvent.date == repeat.date,
            _same_product(repeat_name),
            # hfu-09: a voided record does not keep the animal off the set.
            live_health_event(),
        )
        if not target.include_same_day_repeats:
            # Bounded like matching_count: past the bound it is unknown.
            counted_recorded = (
                await db.execute(
                    select(func.count()).select_from(
                        select(Animal.id)
                        .where(*filters, recorded_same_day)
                        .limit(MAX_PARTIAL_PREVIEW_MATCH_COUNT + 1)
                        .subquery()
                    )
                )
            ).scalar_one()
            already_recorded_count = (
                int(counted_recorded)
                if counted_recorded <= MAX_PARTIAL_PREVIEW_MATCH_COUNT
                else None
            )
            filters.append(~recorded_same_day)
        # The schema admits allow_partial here only without
        # include_same_day_repeats: a repeat review leaves nobody out, so its
        # next set would be the same first 250.
        partial = target.allow_partial
    # Full entities (the age computation needs effective_dob): scalars(), or
    # each row is a one-column Row whose attribute access raises KeyError.
    rows = list(
        (
            await db.execute(
                select(Animal).where(*filters).order_by(Animal.id).limit(target_limit + 1)
            )
        ).scalars()
    )
    if not rows:
        if any(dose.left_out for dose in already_dosed):
            # hfu-17: every quarantine animal of the batch already had the
            # duty's vaccine. The empty set is the reviewed one: recording it
            # closes the duty with no new dose (the release needs it DONE).
            return _BulkTargetSnapshot(
                ids=[],
                identities=[],
                ages=[],
                has_more=False,
                matching_count=None,
                also_asked_by=[],
                already_dosed=already_dosed,
            )
        if repeat is not None and already_recorded_count != 0:
            # Every active animal here already has it recorded: say how many
            # were left out instead of "No active animals match".
            return _BulkTargetSnapshot(
                ids=[],
                identities=[],
                ages=[],
                has_more=False,
                matching_count=0 if partial else None,
                also_asked_by=[],
                already_recorded_count=already_recorded_count,
            )
        raise HTTPException(status_code=400, detail="No active animals match the given scope")
    has_more = len(rows) > target_limit
    if has_more and not partial:
        raise standing_quota(
            detail=(
                SAME_DAY_REPEAT_SCOPE_DETAIL
                if target.include_same_day_repeats
                else (
                    f"Bulk health scope exceeds {target_limit} animals; "
                    "split it into smaller reviewed sets"
                )
            ),
        )
    rows = rows[:target_limit]
    matching_count: int | None = None
    if partial:
        matching_count = len(rows)
        if has_more:
            # Bounded: past the bound the total is unknown (None), not wrong.
            counted = (
                await db.execute(
                    select(func.count()).select_from(
                        select(Animal.id)
                        .where(*filters)
                        .limit(MAX_PARTIAL_PREVIEW_MATCH_COUNT + 1)
                        .subquery()
                    )
                )
            ).scalar_one()
            # A separate statement may see doses committed since the rows
            # were read; the set returned here is still more than one set.
            matching_count = (
                max(int(counted), len(rows) + 1)
                if counted <= MAX_PARTIAL_PREVIEW_MATCH_COUNT
                else None
            )
    ids = [int(row.id) for row in rows]
    ages = [animal.age_months_on(reference_date) for animal in rows]
    recent_doses: tuple[RecentDoseOut, ...] = ()
    same_day_other_products: tuple[SameDayOtherProductOut, ...] = ()
    if repeat is not None and not target.include_same_day_repeats:
        # health-fu-02: the listed animals dosed with this product in the days
        # around the review's date (a set continued another day, or a review
        # dated before a dose already recorded), or with another product of
        # this type on it (set 2 typed another way). A same-day repeat review
        # is the vet's own repeat: nothing to flag.
        recent_doses, same_day_other_products = await _pen_set_dose_report(
            db,
            farm_id,
            ids,
            event_type=repeat.type,
            on=repeat.date,
            product_name=repeat_name,
        )
    also_asked_by: list[list[RoundAskOut]] = []
    if herd_round is not None and round_parts:
        # Another open round asking the same animal for the same vaccine,
        # or (hfu-17) its batch protocol duty giving it: the crew must give
        # it once (one statement each for the whole set).
        component_asked = list(round_parts)
        asks = await other_rounds_asking(db, herd_round, ids, component_asked)
        batch_asks = await batch_duties_asking(db, herd_round, ids, component_asked)
        also_asked_by = [
            [_round_ask_out(ask) for ask in [*asks.get(id_, []), *batch_asks.get(id_, [])]]
            for id_ in ids
        ]
        # health-fu-03: a herd round's pen review marks its pregnant does as
        # the round panel does: below gestation day 45 for its deworming, and
        # her pre-kidding ET + TT pending within 14 days for its ET.
        note_kinds = pregnancy_note_kinds(list(round_parts), batch_duty=False)
    # health-fu-03: a review whose record gives ET says, before anyone doses,
    # which listed animals had an ET dose within 14 days of its date: the
    # record route refuses them unless the vet ordered another dose, or the
    # dose was already given (then the vet gets a check duty).
    et_day: date | None = None
    gives_et_here = (herd_round is not None and bool(ET_TEMPLATES.intersection(round_parts))) or (
        batch_duty is not None
        and ET_TEMPLATE in batch_duty_programmes(batch_duty.title, batch_duty.category)[0]
    )
    if gives_et_here:
        et_day = dose_day
    elif (
        repeat is not None
        and repeat.type == HealthEventType.VACCINE.value
        and dose_gives_et(
            template_name=None,
            schedule_template_name=None,
            product_name=repeat_name,
            disease_target=repeat_target or None,
        )
    ):
        et_day = repeat.date
    recent_et: tuple[EtDoseOut, ...] = ()
    if et_day is not None:
        recent_et = tuple(
            EtDoseOut(animal_id=animal.id, animal_tag=animal.tag_number, date=dose)
            for animal, dose in await nearest_et_doses(db, farm_id, rows, et_day)
        )
    notes: tuple[PregnancyNoteOut, ...] = ()
    if note_kinds:
        notes = tuple(
            _note_out(note)
            for note in await pregnancy_notes(
                db,
                farm_id=farm_id,
                animals=[(animal.id, animal.tag_number) for animal in rows],
                kinds=note_kinds,
                on=dose_day,
            )
        )
    # health-08-worm-checks (H08-GAP): a review whose record is a drench or a
    # PPR, Goat Pox, FMD, HS or CCPP dose marks the listed animals with a
    # record of the other kind less than 7 days from its date, either side.
    gap_kind: GapKind | None = None
    gap_day = dose_day
    if herd_round is not None and round_parts:
        # A worm check's Deworming is a drench; any other component a vaccine.
        if "Deworming" in round_parts:
            gap_kind = "DRENCH"
        elif gap_programmes_of(round_parts):
            gap_kind = "VACCINE"
    elif batch_duty is not None:
        if batch_duty.category == TaskCategory.DEWORMING.value:
            gap_kind = "DRENCH"
        elif gap_programmes_of(batch_duty_programmes(batch_duty.title, batch_duty.category)[0]):
            gap_kind = "VACCINE"
    elif repeat is not None:
        gap_day = repeat.date
        if gives_drench(repeat.type, repeat_substances):
            gap_kind = "DRENCH"
        elif repeat.type == HealthEventType.VACCINE.value and await vaccine_record_gap_programmes(
            db,
            linked=None,
            schedule_template_name=None,
            product_name=repeat_name,
            disease_target=repeat_target or None,
        ):
            gap_kind = "VACCINE"
    gaps: tuple[DrenchVaccineGapOut, ...] = ()
    if gap_kind is not None:
        found = await drench_vaccine_gaps(db, farm_id, ids, gap_day, gives=gap_kind)
        gaps = tuple(
            DrenchVaccineGapOut(
                animal_id=animal.id,
                animal_tag=animal.tag_number,
                date=found[animal.id].date,
                kind=found[animal.id].kind,
                name=found[animal.id].name,
            )
            for animal in rows
            if animal.id in found
        )
    return _BulkTargetSnapshot(
        ids=ids,
        identities=[
            AnimalIdentityOut(id=animal.id, tag_number=animal.tag_number, name=animal.name)
            for animal in rows
        ],
        ages=ages,
        has_more=has_more,
        matching_count=matching_count,
        also_asked_by=also_asked_by,
        already_recorded_count=already_recorded_count,
        already_dosed=already_dosed,
        recent_doses=recent_doses,
        same_day_other_products=same_day_other_products,
        pregnancy_notes=notes,
        recent_et_doses=recent_et,
        drench_vaccine_gaps=gaps,
    )


@router.get("/events/drench-gap-check")
async def drench_gap_check(
    db: DbSession,
    farm: CurrentFarm,
    _perms: MANAGE,
    animal_id: Annotated[int, Query(ge=1, le=MAX_INT32_ID)],
    type: Annotated[HealthEventTypeStr, Query()],
    on: Annotated[date | None, Query()] = None,
    task_id: Annotated[int | None, Query(ge=1, le=MAX_INT32_ID)] = None,
    schedule_template_name: Annotated[PostgresText | None, Query(max_length=120)] = None,
    product_name: Annotated[PostgresText | None, Query(max_length=120)] = None,
    disease_target: Annotated[PostgresText | None, Query(max_length=120)] = None,
    product_ids: Annotated[
        str | None, Query(pattern=r"^[1-9][0-9]{0,9}(,[1-9][0-9]{0,9}){0,3}$")
    ] = None,
) -> DrenchGapCheckOut:
    """health-08-worm-checks (register H08-GAP): before a one-animal record
    is saved, whether it is half of a drench-vaccine pair and the animal's
    records of the other half less than 7 days from its date, either side.

    The record is a drench when it is a DEWORMING record or its product
    names a macrocyclic lactone (an ivermectin injection for mange counts,
    whatever its type); a PPR, Goat Pox, FMD, HS or CCPP dose when the VACCINE
    record gives one, read as every dose reader reads a record
    (record_programme_names): by its schedule template, else by its linked
    duty's programmes (``task_id``: a pending vaccination or deworming duty
    of this animal, or a herd round), else by its product and target text.
    ET, TT and the pre-kidding ET + TT are not spaced. ``applies`` false, or
    an empty list: nothing to warn. A soft warning only; the record route
    never refuses for it. An animal not on this farm or a date in the future
    reads as nothing to warn.
    """
    business_day = today(farm.timezone)
    event_date = on if on is not None else business_day
    animal = (
        await db.execute(select(Animal).where(Animal.id == animal_id, Animal.farm_id == farm.id))
    ).scalar_one_or_none()
    if animal is None or event_date > business_day:
        return DrenchGapCheckOut(applies=False)
    product = (product_name or "").strip() or None
    target = (disease_target or "").strip() or None
    requested = (schedule_template_name or "").strip() or None
    task: Task | None = None
    if task_id is not None:
        task = (
            await db.execute(
                select(Task).where(
                    Task.id == task_id,
                    Task.farm_id == farm.id,
                    Task.status == TaskStatus.PENDING.value,
                    Task.category.in_((TaskCategory.VACCINE.value, TaskCategory.DEWORMING.value)),
                    or_(
                        Task.animal_id == animal.id,
                        and_(Task.animal_id.is_(None), Task.purchase_batch_id.is_(None)),
                    ),
                )
            )
        ).scalar_one_or_none()
    # medicine-register: a registered product's ticked ingredients decide
    # (product_ids, comma-separated), else what the typed name names; a
    # picked vaccine's programmes fill a blank target, as the write fills it.
    substances = recognized_substances(product)
    if product_ids is not None:
        ids = tuple(int(item) for item in product_ids.split(","))
        if any(item > MAX_INT32_ID for item in ids) or len(set(ids)) != len(ids):
            return DrenchGapCheckOut(applies=False)
        resolved = await resolve_record_medicines(
            db,
            farm.id,
            MedicineInputs(
                event_type=type, scope="animal", product_ids=ids, disease_target=target or ""
            ),
            [],
        )
        substances = resolved.row_substances(None)
        product = resolved.product_name or None
        target = resolved.disease_target or None
    gives: GapKind | None = None
    if gives_drench(type, substances):
        gives = "DRENCH"
    elif type == HealthEventType.VACCINE.value:
        if requested is not None:
            programmes = await vaccine_record_gap_programmes(
                db,
                linked=requested,
                schedule_template_name=requested,
                product_name=product,
                disease_target=target,
            )
        elif task is not None:
            programmes = gap_programmes_of(programme_components_for_task(task))
        else:
            programmes = await vaccine_record_gap_programmes(
                db,
                linked=None,
                schedule_template_name=None,
                product_name=product,
                disease_target=target,
            )
        if programmes:
            gives = "VACCINE"
    if gives is None:
        return DrenchGapCheckOut(applies=False)
    found = await drench_vaccine_gaps(db, farm.id, [animal.id], event_date, gives=gives)
    return DrenchGapCheckOut(
        applies=True,
        drench_vaccine_gaps=[
            DrenchVaccineGapOut(
                animal_id=animal.id,
                animal_tag=animal.tag_number,
                date=gap.date,
                kind=gap.kind,
                name=gap.name,
            )
            for gap in (found.get(animal.id),)
            if gap is not None
        ],
    )


@router.get("/events/et-repeat-check")
async def et_repeat_check(
    db: DbSession,
    farm: CurrentFarm,
    _perms: MANAGE,
    animal_id: Annotated[int, Query(ge=1, le=MAX_INT32_ID)],
    on: Annotated[date | None, Query()] = None,
    task_id: Annotated[int | None, Query(ge=1, le=MAX_INT32_ID)] = None,
    schedule_template_name: Annotated[PostgresText | None, Query(max_length=120)] = None,
    product_name: Annotated[PostgresText | None, Query(max_length=120)] = None,
    disease_target: Annotated[PostgresText | None, Query(max_length=120)] = None,
    product_ids: Annotated[
        str | None, Query(pattern=r"^[1-9][0-9]{0,9}(,[1-9][0-9]{0,9}){0,3}$")
    ] = None,
) -> EtRepeatCheckOut:
    """health-fu-03: before a one-animal vaccine record is saved (and before
    the dose is given), the ET dose the record route would refuse it for.

    Read as the record route reads it: the record gives ET by its linked duty
    (``task_id``, that animal's own PENDING vaccine duty), its schedule
    template, or with neither by its product or target text; the dose is any
    ET-giving dose of the animal within ET_REPEAT_WINDOW_DAYS of ``on`` (the
    record's date; default the farm's today), with the pre-kidding booster
    duty's course rule (services/breeding.et_doses_near). ``gives_et`` false,
    or an empty list: nothing to ask. An animal not on this farm, a date in
    the future, or a template the record would refuse reads as nothing to
    ask; the record route still decides. medicine-register: the vaccines
    picked from the farm's list (``product_ids``, comma-separated) stand for
    the typed name, read through the resolver (their canonical name, and
    their programmes filling a blank target, as the write fills it); an id
    not on this farm's active vaccine list answers its 422.
    """
    business_day = today(farm.timezone)
    event_date = on if on is not None else business_day
    animal = (
        await db.execute(select(Animal).where(Animal.id == animal_id, Animal.farm_id == farm.id))
    ).scalar_one_or_none()
    if animal is None or event_date > business_day:
        return EtRepeatCheckOut(gives_et=False)
    task: Task | None = None
    if task_id is not None:
        task = (
            await db.execute(
                select(Task).where(
                    Task.id == task_id,
                    Task.farm_id == farm.id,
                    Task.animal_id == animal.id,
                    Task.status == TaskStatus.PENDING.value,
                    Task.category == TaskCategory.VACCINE.value,
                )
            )
        ).scalar_one_or_none()
    requested = (schedule_template_name or "").strip() or None
    target = (disease_target or "").strip()
    product = (product_name or "").strip()
    if product_ids is not None:
        ids = tuple(int(item) for item in product_ids.split(","))
        if any(item > MAX_INT32_ID for item in ids) or len(set(ids)) != len(ids):
            return EtRepeatCheckOut(gives_et=False)
        resolved = await resolve_record_medicines(
            db,
            farm.id,
            MedicineInputs(
                event_type=HealthEventType.VACCINE.value,
                scope="animal",
                product_ids=ids,
                disease_target=target,
            ),
            [],
        )
        product = resolved.product_name
        target = resolved.disease_target
    template: VaccineTemplate | None = None
    try:
        expected = programme_components_for_task(task) if task is not None else ()
        if expected:
            template = await validated_template(
                db,
                requested or preferred_template_for_target(target, expected),
                HealthEventType.VACCINE.value,
            )
        elif requested is not None:
            template = await validated_template(db, requested, HealthEventType.VACCINE.value)
    except ValueError:
        return EtRepeatCheckOut(gives_et=False)
    if template is None:
        template = await inferred_schedule_template(
            db, HealthEventType.VACCINE.value, product, target
        )
    if not _record_gives_et(template, [], product, target):
        return EtRepeatCheckOut(gives_et=False)
    return EtRepeatCheckOut(
        gives_et=True,
        recent_et_doses=[
            EtDoseOut(animal_id=found.id, animal_tag=found.tag_number, date=dose)
            for found, dose in await nearest_et_doses(
                db,
                farm.id,
                [animal],
                event_date,
                course_booster_due=(
                    task.due_date
                    if task is not None and is_pre_kidding_booster_duty(task)
                    else None
                ),
            )
        ],
    )


@router.post("/events/medicine-check")
async def medicine_check(
    payload: MedicineCheckIn,
    db: DbSession,
    farm: CurrentFarm,
    _perms: MANAGE,
) -> MedicineCheckOut:
    """medicine-register (R22): what the record route would apply to these
    animals, before anyone doses: the products and substances, a banned drug
    or unanswered alternatives (returned, not refused), the hold (days,
    basis, until) and the goats whose hold differs, the cautions the write
    would refuse unless answered, the information notes, each goat's dose
    with its weighing and dilution notes, the routine pairs by goat (a pen's
    drench), the toltrazuril manure heap, the acaricide procedure and test
    dip, and an FMD vaccine's carcass-blemish caution. The same inputs as the
    write; ``animal_ids`` are filtered to this farm's ACTIVE animals. A
    future date answers applies=false; product errors answer their 422s."""
    business_day = today(farm.timezone)
    record_date = payload.date or business_day
    if record_date > business_day or payload.type in NO_DOSE_EVENT_TYPES:
        return MedicineCheckOut(applies=False)
    if payload.dosed_on is not None and not (
        record_date < payload.dosed_on <= record_date + timedelta(days=DOSED_ON_MAX_LAG_DAYS)
        and payload.dosed_on <= business_day
    ):
        raise HTTPException(status_code=422, detail=DOSED_ON_RANGE_DETAIL)
    animals = await active_animals(db, farm.id, payload.animal_ids)
    requested = (payload.schedule_template_name or "").strip() or None
    # I28: a treatment's schedule name names its programme as the write
    # reads it (the exact name in its place); I30: a vaccination's or a
    # deworming's schedule template is checked before its medicines, as the
    # write checks it.
    treatment_link = False
    if payload.type == HealthEventType.TREATMENT.value and requested is not None:
        canonical = await canonical_treatment_programme(db, requested)
        if canonical is not None:
            requested = canonical
            treatment_link = True
    if (
        payload.type in (HealthEventType.VACCINE.value, HealthEventType.DEWORMING.value)
        or treatment_link
    ):
        try:
            await validated_template(db, requested, payload.type)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    task: Task | None = None
    if payload.task_id is not None and payload.task_id <= MAX_INT32_ID:
        task = (
            await db.execute(
                select(Task).where(
                    Task.id == payload.task_id,
                    Task.farm_id == farm.id,
                    Task.status == TaskStatus.PENDING.value,
                )
            )
        ).scalar_one_or_none()
    inputs = MedicineInputs(
        event_type=payload.type,
        scope=payload.scope,
        product_ids=tuple(payload.product_ids or ()),
        product_name=(payload.product_name or "").strip(),
        disease_target=(payload.disease_target or "").strip(),
        route=payload.route,
        course_days=payload.course_days,
        withdrawal_until=payload.withdrawal_until,
        prohibited_already_given=payload.prohibited_already_given,
        no_medicine_given=payload.no_medicine_given,
        omitted_products=tuple(
            (item.animal_id, item.product_id) for item in payload.omitted_products or ()
        ),
        alternatives_given=(
            tuple(payload.alternatives_given) if payload.alternatives_given is not None else None
        ),
        given_before_purchase=payload.given_before_purchase,
        dosed_on=payload.dosed_on,
        anti_coccidial_link=treatment_link and requested == ANTI_COCCIDIAL_TEMPLATE,
        treatment_programme_link=treatment_link,
        schedule_template_name=requested or "",
    )
    resolved = await resolve_record_medicines(
        db, farm.id, inputs, [animal.id for animal in animals], check=True
    )
    product_refs = [
        MedicineProductRefOut(
            id=product.id,
            name=product.name,
            kind=cast(MedicineKindStr, product.kind),
            route=cast(AdministrationRouteStr | None, product.route),
        )
        for product in resolved.products
    ]
    archived_refs = [
        MedicineProductRefOut(
            id=product.id,
            name=product.name,
            kind=cast(MedicineKindStr, product.kind),
            route=cast(AdministrationRouteStr | None, product.route),
        )
        for product in resolved.archived_matches
    ]
    base = MedicineCheckOut(
        applies=True,
        registered=bool(resolved.products),
        product_name=resolved.product_name or None,
        products=product_refs,
        archived_matches=archived_refs,
        prohibited=list(resolved.prohibited),
        alternatives=[list(group) for group in resolved.alternatives],
    )
    if resolved.prohibited and not payload.prohibited_already_given:
        base.substances = list(resolved.row_substances(None))
        return base
    if payload.type == HealthEventType.VACCINE.value:
        # I28, I29: what the vaccination would be credited for, as the
        # write reads it (its template, or a linked duty's programme for its
        # target, and the target its vaccines fill), against what its
        # registered vaccines protect against.
        linked = requested
        if linked is None and task is not None and task.category == payload.type:
            components = programme_components_for_task(task)
            if components:
                linked = preferred_template_for_target(resolved.disease_target, components)
        credited = record_programme_names(
            linked=linked,
            event_type=payload.type,
            schedule_template_name=linked,
            product_name=resolved.product_name,
            disease_target=resolved.disease_target,
            programmes=SEEDED_PROGRAMMES,
        )
        refusal = vaccine_credit_refusal(resolved.products, credited, SEEDED_PROGRAMMES)
        if refusal is not None:
            raise refusal
    row_ids: list[int | None] = [animal.id for animal in animals] or [None]
    rows = row_facts(resolved, row_ids, record_date)
    rules = [row.rule_until for row in rows.values() if row.rule_until is not None]
    below_rule = (
        payload.withdrawal_until is not None
        and bool(rules)
        and payload.withdrawal_until < max(rules)
        and not payload.prohibited_already_given
    )
    if payload.withdrawal_until is not None and not payload.prohibited_already_given:
        rows = {
            animal_id: replace(row, until=payload.withdrawal_until)
            for animal_id, row in rows.items()
        }
    lead = next(
        (row for row in rows.values() if not resolved.omitted.get(row.animal_id or 0)),
        next(iter(rows.values())),
    )
    base.substances = list(lead.substances)
    if lead.withdrawal is not None:
        base.withdrawal = MedicineWithdrawalOut(
            days=lead.withdrawal.days,
            rule=lead.withdrawal.rule,
            until=lead.rule_until,
            course_days=lead.course_days,
            source_substance=lead.withdrawal.source_substance,
            source_product_id=lead.withdrawal.source_product_id,
        )
    base.effective_until = lead.until
    base.below_rule = below_rule
    base.rows = [
        MedicineRowHoldOut(
            animal_id=row.animal_id,
            until=row.until,
            rule=row.withdrawal.rule if row.withdrawal is not None else None,
            substances=list(row.substances),
        )
        for row in rows.values()
        if row.animal_id is not None
        and (row.until, row.substances) != (lead.until, lead.substances)
    ]
    base.manure_heap_until = lead.manure_heap_until
    base.anti_coccidial_unknown = lead.anti_coccidial_unknown
    every = {code for row in rows.values() for code in row.substances} | set(
        recognized_substances(inputs.product_name)
        if not resolved.products and payload.type in SUBSTANCE_EVENT_TYPES
        else ()
    )
    base.acaricide = bool(every & set(ACARICIDES))
    base.test_dip = base.acaricide and payload.scope in ("bucket", "batch")
    dose_day = payload.dosed_on or record_date
    tags = {animal.id: animal.tag_number for animal in animals}
    # medicine-fu-01: the paperwork, the tick question and the farm's tick
    # drug, from the very functions the write applies (check-write parity).
    exempt = payload.given_before_purchase or payload.prohibited_already_given
    paperwork = await prescription_needs(
        db,
        farm.id,
        animals,
        rows,
        seller=payload.given_before_purchase,
        prohibited_given=payload.prohibited_already_given,
        facts=PrescriptionFacts(),
    )
    if paperwork.ask is not None:
        base.prescription = PrescriptionAskOut(
            substances=list(paperwork.ask.substances),
            reserve=list(paperwork.ask.reserve),
            category=cast("Any", paperwork.ask.category),
            culture_only=paperwork.ask.culture_only,
            culture_reason=cast("Any", paperwork.ask.culture_reason),
        )
    if animals:
        ask = await tick_check_ask(
            db,
            farm.id,
            event_type=payload.type,
            scope=payload.scope,
            bucket=payload.bucket,
            purchase_batch_id=payload.purchase_batch_id,
            rows=rows,
            animals=animals,
            exempt=exempt,
            business_day=business_day,
        )
        if ask is not None:
            base.tick_check = _tick_ask_out(ask)
    if base.acaricide:
        base.tick_drug = tick_drug_out(await farm_tick_failures(db, farm.id))
    if animals:
        cautions = await medicine_cautions(
            db,
            farm.id,
            animals,
            rows,
            event_type=payload.type,
            exempt=exempt,
            route=record_route(resolved),
        )
        base.cautions = [
            MedicineCautionOut(
                kind=caution.kind,
                animal_id=caution.animal_id,
                animal_tag=tags.get(caution.animal_id) if caution.animal_id is not None else None,
                requires_ack=True,
                params=dict(caution.params),
            )
            for caution in cautions
        ]
        pairs: dict[int, RoutinePair | None] = {}
        if payload.type == HealthEventType.DEWORMING.value and payload.scope != "batch":
            pairs = await routine_pairs(db, farm.id, animals, dose_day)
            grouped: dict[RoutinePair, list[int]] = {}
            for animal_id, pair in pairs.items():
                if pair is not None:
                    grouped.setdefault(pair, []).append(animal_id)
            base.pairs = [
                MedicinePairOut(
                    pair=pair, substances=list(ROUTINE_DRENCH_PAIRS[pair]), animal_ids=ids
                )
                for pair, ids in grouped.items()
            ]
        base.notes = [
            MedicineNoteOut(kind=note.kind, animal_id=note.animal_id, params=dict(note.params))
            for note in information_notes(rows, pairs, event_type=payload.type)
        ]
        if payload.type in DOSING_EVENT_TYPES and (resolved.products or resolved.text_substances):
            weights = await latest_weights(db, farm.id, [animal.id for animal in animals], dose_day)
            base.doses = [
                MedicineDoseOut(
                    animal_id=line.animal_id,
                    product_id=line.product_id,
                    substance=line.substance,
                    weight_kg=float(line.weight_kg) if line.weight_kg is not None else None,
                    weight_date=line.weight_date,
                    band_kg=float(line.band_kg) if line.band_kg is not None else None,
                    mg=float(line.mg) if line.mg is not None else None,
                    ml=float(line.ml) if line.ml is not None else None,
                    own_weight=line.own_weight,
                    dilute=line.dilute,
                    note=line.note,
                )
                for line in dose_lines(
                    resolved,
                    animals,
                    weights,
                    dose_day,
                    {
                        row.animal_id: row.last_dose
                        for row in rows.values()
                        if row.animal_id is not None
                    },
                    # Levamisole another record already gave her on this
                    # dose day: no second dose shown (round-5 repair).
                    given_earlier(cautions),
                )
            ]
    if payload.type == HealthEventType.VACCINE.value:
        templates = list((await db.execute(select(VaccineTemplate))).scalars())
        programmes = set(
            record_programme_names(
                linked=requested,
                event_type=payload.type,
                schedule_template_name=requested,
                product_name=resolved.product_name,
                disease_target=resolved.disease_target,
                programmes=templates,
            )
        )
        if task is not None:
            programmes |= set(programme_components_for_task(task))
        if FMD_PROGRAMME in programmes:
            base.fmd_blemish_caution_until = dose_day + timedelta(
                days=FMD_BLEMISH_SALE_CAUTION_DAYS
            )
    # A seller's dose and a banned drug already given take no dose day (the
    # write refuses dosed_on on them, I24).
    base.dose_day_matters = (
        record_date < business_day
        and not payload.given_before_purchase
        and not payload.prohibited_already_given
        and (
            any(
                row.rule_until is not None or row.manure_heap_until is not None
                for row in rows.values()
            )
            or base.fmd_blemish_caution_until is not None
            or bool(base.cautions)
        )
    )
    return base


@router.post("/events/preview")
async def preview_bulk_event_targets(
    payload: HealthBulkTargetIn,
    db: DbSession,
    farm: CurrentFarm,
    _perms: MANAGE,
) -> HealthBulkTargetPreviewOut:
    """Return the exact, bounded active-animal snapshot a bulk write must present.

    With allow_partial, a started herd round's preview returns the first
    set of the animals still needing the component, in animal-id order, and
    has_more when more remain after it (health-05).

    An unlinked bucket review with repeat_check leaves out (and counts) the
    animals already recorded with that type and product on that date, and
    with allow_partial returns the pen in sets the same way (hfu-10).

    Such a review (without include_same_day_repeats) also reports, for the
    animals it lists, the latest dose of the same type and product within 7
    days of its date, before or after it (recent_doses: the write then needs
    recent_dose_acknowledged) and the other products of that type recorded on
    its date (same_day_other_products, only reported) (health-fu-02).

    A linked batch protocol duty's review lists in already_dosed the batch's
    quarantine animals that already had its vaccine since arrival (hfu-17):
    left out of the set for a single-programme duty (every one of them: an
    empty set, which closes the duty), kept and marked for ET + Tetanus. The
    ET + Tetanus duty also reports a pregnant arrival's pre-kidding ET + TT
    (health-fu-03). Only doses dated up to event_date (the record's date,
    default today) count, as in the record route.

    health-fu-03: pregnancy_notes marks the listed does with an open
    pregnancy on that date: NO_BENZIMIDAZOLE below gestation day 45 on a
    deworming list (the quarantine's day-4 duty, a herd deworming round's
    pen), LIVE_VACCINE on the quarantine's PPR and Goat Pox duties, and
    PRE_KIDDING_ET on its ET + Tetanus duty and a herd round's ET pen when
    her pre-kidding ET + TT is pending within 14 days. Nobody is left out for
    it. A review whose record gives ET (a herd round's ET, the ET + Tetanus
    duty, a pen-set review of a vaccine whose product names ET) lists in
    recent_et_doses the listed animals with an ET dose within 14 days of its
    date: the write then needs et_repeat_acknowledged or
    et_repeat_already_given.
    """
    snapshot = await _bulk_target_snapshot(
        db, farm.id, payload, reference_date=today(farm.timezone)
    )
    return HealthBulkTargetPreviewOut(
        scope=payload.scope,
        bucket=payload.bucket,
        purchase_batch_id=payload.purchase_batch_id,
        task_id=payload.task_id,
        round_component=payload.round_component,
        target_animal_ids=snapshot.ids,
        target_animals=snapshot.identities,
        target_animal_ages_months=snapshot.ages,
        target_count=len(snapshot.ids),
        max_targets=(
            MAX_BULK_BUCKET_TARGETS if payload.scope == "bucket" else MAX_BULK_HEALTH_TARGETS
        ),
        has_more=snapshot.has_more,
        matching_count=snapshot.matching_count,
        already_recorded_count=snapshot.already_recorded_count,
        target_animal_also_asked_by=snapshot.also_asked_by,
        already_dosed=list(snapshot.already_dosed),
        recent_doses=list(snapshot.recent_doses),
        same_day_other_products=list(snapshot.same_day_other_products),
        pregnancy_notes=list(snapshot.pregnancy_notes),
        recent_et_doses=list(snapshot.recent_et_doses),
        drench_vaccine_gaps=list(snapshot.drench_vaccine_gaps),
    )


async def _pending_batch_duty_programmes(
    db: DbSession, farm: Farm, task_id: int | None
) -> tuple[tuple[str, ...], bool]:
    """A PENDING linked batch duty's programmes and ET + Tetanus flag (hfu-17).

    Read without a lock: the caller locks the duty after the animals. Its
    title and category never change (no route edits a duty's title), and a
    duty that is no longer PENDING keeps the exact-set rule, so its record is
    refused as before ("Linked health task is not pending or compatible"),
    never as a stale review. A duty closed in between makes the reviewed set
    stale at worst, a 409 either way.
    """
    if task_id is None or task_id > MAX_INT32_ID:
        return (), False
    duty = (
        await db.execute(
            select(Task.title, Task.category).where(
                Task.id == task_id,
                Task.farm_id == farm.id,
                Task.status == TaskStatus.PENDING.value,
            )
        )
    ).one_or_none()
    return batch_duty_programmes(duty.title, duty.category) if duty is not None else ((), False)


async def _lock_event_targets(
    db: DbSession,
    farm: Farm,
    payload: HealthEventIn,
    *,
    linked_batch_id: int | None = None,
) -> tuple[list[Animal], PurchaseBatch | None, int | None]:
    if payload.scope == "animal":
        animal = (
            (
                await db.execute(
                    select(Animal)
                    .where(Animal.id == payload.animal_id, Animal.farm_id == farm.id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if payload.animal_id is not None and payload.animal_id <= MAX_INT32_ID
            else None
        )
        if animal is None or animal.status != AnimalStatus.ACTIVE.value:
            raise HTTPException(status_code=400, detail="No active animals match the given scope")
        return [animal], None, None

    expected = payload.expected_animal_ids
    # hfu-17: a linked batch duty may review an empty set, when every animal
    # of its batch already had the duty's vaccine; the linked branch decides.
    if expected is None or (
        not expected
        and (
            linked_batch_id is None
            or payload.scope != "batch"
            or payload.purchase_batch_id != linked_batch_id
        )
    ):
        raise lifecycle_conflict(detail=NON_EMPTY_SNAPSHOT_DETAIL)
    target_limit = MAX_BULK_BUCKET_TARGETS if payload.scope == "bucket" else MAX_BULK_HEALTH_TARGETS
    if len(expected) > target_limit:
        raise standing_quota(
            detail=f"Bulk health events are limited to {target_limit} animals",
        )
    if len(set(expected)) != len(expected):
        raise lifecycle_conflict(
            detail="Reviewed target snapshot contains duplicate animal ids",
        )
    if any(animal_id > MAX_INT32_ID for animal_id in expected):
        raise stale_state_conflict(detail="Reviewed target snapshot is stale")

    expected_ids = sorted(expected)
    # A linked quarantine protocol duty covers the whole authoritative batch,
    # not an arbitrary reviewed subset. Lock every ACTIVE batch animal in
    # canonical id order before the linked Task, derive the QUARANTINE set,
    # and compare exact ids: that set, less (hfu-17) the animals that already
    # had a single-programme duty's vaccine since arrival, the same rule the
    # review applied (batch_duty_doses). A
    # normal unlinked bulk ledger entry intentionally keeps snapshot semantics
    # (late entrants are not silently added), so this stronger rule is scoped
    # only to a compatible task's purchase batch.
    if linked_batch_id is not None:
        if payload.scope != "batch" or payload.purchase_batch_id != linked_batch_id:
            raise HTTPException(
                status_code=422,
                detail="Health event scope must match the linked batch",
            )
        locked_batch_animals = list(
            (
                await db.execute(
                    select(Animal)
                    .where(
                        Animal.farm_id == farm.id,
                        Animal.purchase_batch_id == linked_batch_id,
                        Animal.status == AnimalStatus.ACTIVE.value,
                    )
                    .order_by(Animal.id)
                    .with_for_update()
                )
            ).scalars()
        )
        # Lock every ACTIVE animal in the batch, then derive the current
        # quarantine cohort from the locked rows. Locking only rows whose
        # bucket was already QUARANTINE left a predicate phantom: an active
        # history-corrected outsider could move back into QUARANTINE after the
        # snapshot but before this linked protocol task committed. The move
        # and health paths now serialize on that outsider as well, so either
        # its move wins and makes the reviewed ids stale, or the event
        # completes before it enters the target cohort.
        animals = [
            animal
            for animal in locked_batch_animals
            if animal.current_bucket == Bucket.QUARANTINE.value
        ]
        templates, combined = await _pending_batch_duty_programmes(db, farm, payload.task_id)
        if animals and templates and not combined:
            # hfu-17: read under the animal locks, which every health writer
            # takes before it records a dose, so this set cannot change
            # before commit. The ET + Tetanus duty keeps the exact set.
            # health-fu-03: up to the record's date, as the review read them
            # (a dose dated after a backdated record did not keep the animal
            # from this one).
            business_day = today(farm.timezone)
            dosed = {
                dose.animal_id
                for dose in await batch_duty_doses(
                    db,
                    farm_id=farm.id,
                    purchase_batch_id=linked_batch_id,
                    templates=templates,
                    review_day=(
                        min(business_day, payload.date)
                        if payload.date is not None
                        else business_day
                    ),
                    animal_ids=[animal.id for animal in animals],
                )
            }
            to_record = [animal for animal in animals if animal.id not in dosed]
        else:
            to_record = animals
        if not expected_ids and (not animals or to_record):
            # An empty review closes the duty only when every quarantine
            # animal already had its vaccine.
            raise lifecycle_conflict(detail=NON_EMPTY_SNAPSHOT_DETAIL)
        if not animals or [animal.id for animal in to_record] != expected_ids:
            raise stale_state_conflict(
                detail=(
                    "Reviewed target snapshot does not match the linked batch's "
                    "active quarantine animals"
                ),
            )
        animals = to_record
        linked_batch = (
            await db.execute(
                select(PurchaseBatch).where(
                    PurchaseBatch.id == linked_batch_id,
                    PurchaseBatch.farm_id == farm.id,
                )
            )
        ).scalar_one_or_none()
        if linked_batch is None:
            raise stale_state_conflict(detail="Reviewed target snapshot is stale")
        return animals, linked_batch, linked_batch.id

    animals = list(
        (
            await db.execute(
                select(Animal)
                .where(Animal.farm_id == farm.id, Animal.id.in_(expected_ids))
                .order_by(Animal.id)
                .with_for_update()
            )
        ).scalars()
    )
    if [animal.id for animal in animals] != expected_ids:
        raise stale_state_conflict(detail="Reviewed target snapshot is stale")

    batch: PurchaseBatch | None = None
    batch_id: int | None = None
    if payload.scope == "bucket":
        stable = all(
            animal.status == AnimalStatus.ACTIVE.value and animal.current_bucket == payload.bucket
            for animal in animals
        )
    else:
        batch = (
            (
                await db.execute(
                    select(PurchaseBatch).where(
                        PurchaseBatch.id == payload.purchase_batch_id,
                        PurchaseBatch.farm_id == farm.id,
                    )
                )
            ).scalar_one_or_none()
            if payload.purchase_batch_id is not None and payload.purchase_batch_id <= MAX_INT32_ID
            else None
        )
        batch_id = batch.id if batch is not None else None
        # Batch scope targets the batch's ACTIVE QUARANTINE set — the count
        # /purchase-batches advertised when the operator chose the batch and
        # the set the preview snapshot presented for review. An animal
        # released from quarantine between preview and write has left that
        # set, so the snapshot is stale rather than silently dosing an
        # already-released animal.
        stable = batch_id is not None and all(
            animal.status == AnimalStatus.ACTIVE.value
            and animal.purchase_batch_id == batch_id
            and animal.current_bucket == Bucket.QUARANTINE.value
            for animal in animals
        )
    if not stable:
        raise stale_state_conflict(detail="Reviewed target snapshot is stale")
    return animals, batch, batch_id


async def _record_event_mutation(
    payload: HealthEventIn,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    membership: CurrentMembership,
    perms: set[str],
) -> HealthEventMutationOut:
    """One HealthEvent row per targeted ACTIVE animal.

    A task-linked event must match the task's exact scope, health type and
    seeded schedule template. This prevents a generic health note from
    completing an unrelated quarantine vaccine duty.
    """
    # Canonical mutation order is ANIMAL(S, ascending id) -> TASK. Animal
    # status changes take the same order before skipping linked duties. Taking
    # the task first here let a status change hold the animal while waiting on
    # this task, as this request held the task while waiting on that animal --
    # a genuine PostgreSQL deadlock rather than a harmless serialization.
    linked_batch_id: int | None = None
    if payload.task_id is not None and payload.task_id <= MAX_INT32_ID:
        linked_task = (
            await db.execute(
                select(Task.purchase_batch_id, Task.recur_days).where(
                    Task.id == payload.task_id,
                    Task.farm_id == farm.id,
                    Task.category.in_((TaskCategory.VACCINE.value, TaskCategory.DEWORMING.value)),
                )
            )
        ).one_or_none()
        if linked_task is not None:
            linked_batch_id = linked_task.purchase_batch_id
            if linked_task.recur_days is not None:
                # Completing a recurring form-linked duty is a net-zero manual
                # queue transition (PENDING -> DONE plus one PENDING successor),
                # so it does not need a free capacity slot. It does need the
                # same transaction-scoped queue mutex as the generic task
                # completion route: take FARM before ANIMAL(S) -> TASK so every
                # recurring successor and count-changing manual-task mutation
                # shares one lock order.
                await lock_manual_task_queue(db, farm)
    animals, batch, batch_id = await _lock_event_targets(
        db,
        farm,
        payload,
        linked_batch_id=linked_batch_id,
    )
    if not animals and (payload.cost is not None or payload.suspected_scheduled_disease):
        # hfu-17: the empty batch-duty record writes no event.
        raise HTTPException(status_code=422, detail=NOTHING_LEFT_TO_RECORD_DETAIL)
    task: Task | None = None
    round_: HealthRound | None = None
    round_components: list[str] = []
    linked_task_id = (
        payload.task_id if payload.task_id is not None and payload.task_id <= MAX_INT32_ID else None
    )
    # Open herd rounds that also ask these animals (health-03): the dose is
    # credited to them too (credit_open_rounds). Lock them with the linked
    # task in one ascending-id pass, after the animals, so two events
    # recorded through two overlapping rounds take their task locks in the
    # same order.
    crediting_ids: list[int] = []
    if payload.type in (HealthEventType.VACCINE.value, HealthEventType.DEWORMING.value):
        crediting_ids = await open_round_task_ids(
            db, farm.id, [animal.id for animal in animals], payload.type
        )
    # health-fu-03: the PENDING pre-kidding ET + TT duties of these animals,
    # whose ET clause an ET-giving dose rewrites (refresh_pre_kidding_et_clauses),
    # are locked in the same ascending-id pass.
    pre_kidding_ids: list[int] = []
    # kidding-litter-and-colostrum: the kidding's vaccine duties of these
    # animals (a kid's early ET, a dam's dose owed after kidding), which a dose
    # recorded another way closes (close_answered_kidding_doses), are locked
    # in the same pass.
    kidding_dose_ids: list[int] = []
    if payload.type == HealthEventType.VACCINE.value:
        pre_kidding_ids = await pending_pre_kidding_task_ids(
            db, farm.id, [animal.id for animal in animals]
        )
        kidding_dose_ids = await pending_kidding_dose_task_ids(
            db, farm.id, [animal.id for animal in animals]
        )
    lock_ids = sorted(
        set(crediting_ids)
        | set(pre_kidding_ids)
        | set(kidding_dose_ids)
        | ({linked_task_id} if linked_task_id is not None else set())
    )
    locked_tasks: dict[int, Task] = {}
    if lock_ids:
        locked_tasks = {
            locked.id: locked
            for locked in (
                await db.execute(
                    select(Task)
                    .where(Task.farm_id == farm.id, Task.id.in_(lock_ids))
                    .order_by(Task.id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalars()
        }
    if linked_task_id is not None:
        task = locked_tasks.get(linked_task_id)

    event_date = payload.date or today(farm.timezone)
    try:
        require_farm_not_future(event_date, farm, "health event date")
        for animal in animals:
            # health-fu-04: the flag is for a bought animal's dose dated
            # before its purchase. Checked under the animal lock, which a
            # purchase-date correction also takes.
            if payload.given_before_purchase and (
                animal.purchase_date is None or event_date >= animal.purchase_date
            ):
                raise ValueError(GIVEN_BEFORE_PURCHASE_DATE_DETAIL)
            # hfu-16: a seller's dose (HealthEventIn allows the flag only for
            # one animal's unlinked vaccine or deworming record) may predate
            # the purchase date, never the birth date.
            require_animal_event_chronology(
                animal,
                event_date,
                "Health event",
                allow_before_purchase=payload.given_before_purchase,
            )
        if batch is not None and event_date < batch.date:
            raise ValueError("Health event cannot predate the purchase batch")
        if payload.product_manufactured_on is not None:
            # Product provenance naturally predates some animals and even
            # their acquisition; only the product/event timeline applies.
            require_farm_not_future(
                payload.product_manufactured_on, farm, "product_manufactured_on"
            )
        for field_name, value in (
            ("authority_notified_at", payload.authority_notified_at),
            ("isolation_started_at", payload.isolation_started_at),
        ):
            if value is not None:
                require_farm_not_future(value, farm, field_name)
                for animal in animals:
                    require_animal_event_chronology(animal, value, field_name)
        if (
            payload.product_manufactured_on is not None
            and payload.product_manufactured_on > event_date
        ):
            raise ValueError("product manufacture date cannot follow the health event")
        if payload.vaccine_valid_until is not None and payload.vaccine_valid_until < event_date:
            raise ValueError("vaccine validity cannot predate the health event")
        if payload.dosed_on is not None:
            # medicine-register (R31): the day the doses were given, after
            # the record's date (an hfu-10 set saved under an earlier
            # treatment's date), within 30 days of it, never in the future.
            require_farm_not_future(payload.dosed_on, farm, "dosed_on")
            if not (
                event_date < payload.dosed_on <= event_date + timedelta(days=DOSED_ON_MAX_LAG_DAYS)
            ):
                raise ValueError(DOSED_ON_RANGE_DETAIL)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if payload.next_due_date is not None and payload.next_due_date <= event_date:
        raise HTTPException(
            status_code=422, detail="next_due_date must be after the health event date"
        )
    if payload.next_due_date is not None and (payload.next_due_date - event_date).days > 3650:
        # Same re-check-after-farm-date-resolution pattern as withdrawal_until: the schema-level
        # pair checks only ran when the client supplied an explicit event date, so a far
        # next_due_date against the defaulted business date used to reach
        # ck_health_events_next_due_horizon and surface as a raw IntegrityError 500.
        raise HTTPException(
            status_code=422,
            detail="next_due_date cannot be more than 10 years after the health event date",
        )
    if payload.product_expires_on is not None and payload.product_expires_on < event_date:
        raise HTTPException(
            status_code=422, detail="product expiry cannot predate the health event"
        )
    if payload.withdrawal_until is not None and payload.withdrawal_until < event_date:
        raise HTTPException(
            status_code=422,
            detail="withdrawal_until cannot be before the health event date",
        )
    if (
        payload.withdrawal_until is not None
        and (payload.withdrawal_until - event_date).days > MAX_WITHDRAWAL_DAYS
    ):
        # HealthEventIn can only compare this pair when the client supplied an
        # explicit event date.  The operational default is the farm's business
        # date, so enforce the same ceiling again after resolving it here.
        raise HTTPException(
            status_code=422,
            detail=(
                f"withdrawal_until cannot be more than {MAX_WITHDRAWAL_DAYS} days "
                "after the health event date"
            ),
        )

    disease_target = (payload.disease_target or "").strip()
    # health-06: the target as entered. One with no recognised token (a dash,
    # the vaccine's name in Telugu: target_is_blank) names nothing this
    # server can read; a linked record stores its duty's canonical target in
    # its place (below) and keeps this text in its notes, and a restriction
    # it places keeps it as the suspicion's words.
    entered_target = disease_target
    notes = (payload.notes or "").strip()
    # The vaccines the operator confirmed (schedule_components), checked
    # against the linked duty below.
    confirmed: tuple[str, ...] | None = None
    requested_template = (payload.schedule_template_name or "").strip() or None
    # medicine-register (I28): a treatment's schedule name that names a
    # TREATMENT programme as the dose readers read it (case and spacing:
    # "anti-coccidial drench") is that programme: its exact name is stored
    # and linked, and the medicine rules read the same programme. Any other
    # schedule name on a treatment stays free text, unlinked.
    treatment_link = False
    if payload.type == HealthEventType.TREATMENT.value and requested_template is not None:
        canonical = await canonical_treatment_programme(db, requested_template)
        if canonical is not None:
            requested_template = canonical
            treatment_link = True
    template_name: str | None
    template = None
    # I30: the template-type refusal (a vaccination or deworming naming the
    # drench, an unknown name) comes before the medicines are read.
    if (
        payload.type in (HealthEventType.VACCINE.value, HealthEventType.DEWORMING.value)
        or treatment_link
    ):
        try:
            template = await validated_template(db, requested_template, payload.type)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    # medicine-register (design D, route order L2): the record's medicines are
    # resolved under the animal locks before the duty checks, so every
    # refusal (a banned drug, unanswered alternatives, a programme its
    # medicines cannot give, a bad omission) comes before any write and a
    # registered vaccine's programmes fill a blank target first. The empty
    # batch-duty close writes no event and resolves nothing.
    medicine_inputs = MedicineInputs(
        event_type=payload.type,
        scope=payload.scope,
        product_ids=tuple(payload.product_ids or ()),
        product_name=(payload.product_name or "").strip(),
        disease_target=disease_target,
        route=payload.route,
        course_days=payload.course_days,
        withdrawal_until=payload.withdrawal_until,
        withdrawal_authority=(payload.withdrawal_authority or "").strip(),
        prohibited_already_given=payload.prohibited_already_given,
        no_medicine_given=payload.no_medicine_given,
        omitted_products=tuple(
            (item.animal_id, item.product_id) for item in payload.omitted_products or ()
        ),
        alternatives_given=(
            tuple(payload.alternatives_given) if payload.alternatives_given is not None else None
        ),
        given_before_purchase=payload.given_before_purchase,
        dosed_on=payload.dosed_on,
        anti_coccidial_link=treatment_link and requested_template == ANTI_COCCIDIAL_TEMPLATE,
        treatment_programme_link=treatment_link,
        schedule_template_name=requested_template or "",
    )
    resolved = (
        await resolve_record_medicines(
            db, farm.id, medicine_inputs, [animal.id for animal in animals]
        )
        if animals
        else None
    )
    if resolved is not None:
        disease_target = resolved.disease_target
    if payload.type in (HealthEventType.VACCINE.value, HealthEventType.DEWORMING.value):
        template_name = str(template.name) if template is not None else None
        if template_name is not None and not target_matches_template(disease_target, template_name):
            raise HTTPException(
                status_code=422,
                detail="Disease target does not match the selected schedule template",
            )
    else:
        # health-07: a treatment linked to its TREATMENT programme (above)
        # stores the programme's name. A treatment/footbath/vitamin/exam/
        # fecal-exam follow-up has no seeded programme item, but
        # next_due_date still requires a stated schedule and authority
        # (ck_health_events_next_due_provenance). Keep that provenance as
        # free text: binding it to a VaccineTemplate is what the DB forbids
        # (ck_health_events_schedule_template_type — a template id exists
        # only for a record of its programme's own type, so validated_template
        # rejects EXAM/FECAL_EXAM exactly like an unlinked TREATMENT), not
        # naming the schedule.
        template_name = requested_template

    if payload.task_id is not None:
        if (
            task is None
            or task.farm_id != farm.id
            or task.status != TaskStatus.PENDING.value
            or task.category not in (TaskCategory.VACCINE.value, TaskCategory.DEWORMING.value)
        ):
            raise lifecycle_conflict(detail="Linked health task is not pending or compatible")
        # Same assignment rule as the duties page — the record form is not a
        # backdoor around task RBAC. The 403 aborts before the event is saved.
        # A tasks.view_all holder (duties-03) may close a team duty here, as
        # on the duty board.
        if not await visible_to(db, task, user, farm, membership, perms=perms, lock_assignee=True):
            raise HTTPException(status_code=403, detail="This duty is not assigned to you")
        if task.category != payload.type:
            raise HTTPException(
                status_code=422, detail="Health event type must match the linked task"
            )
        if event_date < task.due_date and not is_void_catch_up_round(task):
            # hfu-09: a void catch-up takes the right dose with its true,
            # earlier date (a go-live correction recorded through the duty);
            # its own rule then decides whether that dose answers it.
            raise lifecycle_conflict(detail="This linked health duty is not due yet")
        if task.purchase_batch_id is not None:
            if payload.scope != "batch" or batch_id != task.purchase_batch_id:
                raise HTTPException(
                    status_code=422, detail="Health event scope must match the linked batch"
                )
        elif task.animal_id is not None:
            if payload.scope != "animal" or payload.animal_id != task.animal_id:
                raise HTTPException(
                    status_code=422, detail="Health event scope must match the linked animal"
                )
        else:
            # Herd duties accumulate per-animal evidence across reviewed pens.
            if payload.scope not in ("bucket", "batch"):
                raise HTTPException(
                    status_code=422,
                    detail=("A herd-level round closes via a bucket- or batch-scoped health event"),
                )
        # Task-aware (health-03): a young-stock round's programmes are its
        # server-owned components, every other duty's come from its title.
        expected_templates = programme_components_for_task(task)
        if payload.schedule_components is not None and not expected_templates:
            raise HTTPException(status_code=422, detail=SCHEDULE_COMPONENTS_NEED_DUTY_DETAIL)
        if expected_templates:
            if template_name is not None and template_name not in expected_templates:
                raise HTTPException(
                    status_code=422, detail="Health template does not match the linked task"
                )
            herd = is_herd_round(task)
            # health-06: the vaccines the duty asks for. A combined-product
            # duty (the day-20 ET + Tetanus, the pre-kidding ET + TT) is one
            # dose of ET and TT, whatever template it is filed under.
            combined = () if herd else combined_product_components(task.title, task.category)
            if payload.schedule_components is not None:
                try:
                    confirmed = confirmed_schedule_components(
                        payload.schedule_components,
                        combined or expected_templates,
                        combined=bool(combined),
                        herd_round=herd,
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from None
            if not target_is_blank(disease_target):
                if not target_matches_programme(disease_target, task):
                    raise HTTPException(
                        status_code=422, detail="Disease target does not match the linked task"
                    )
                if (
                    herd
                    and confirmed is not None
                    and {
                        name
                        for name in expected_templates
                        if target_matches_template(disease_target, name)
                    }
                    != set(confirmed)
                ):
                    raise HTTPException(status_code=422, detail=SCHEDULE_COMPONENTS_TARGET_DETAIL)
            elif entered_target and confirmed is None:
                # health-06: a target that names nothing readable cannot say
                # a combined dose gave both vaccines (it closed the
                # pre-kidding ET + TT duty after ET alone), nor which vaccine
                # of a multi-vaccine round was given (it was filed as the
                # round's first). The form's ticks, or the template, say so.
                if combined:
                    raise HTTPException(status_code=422, detail=COMBINED_TARGET_UNREADABLE_DETAIL)
                if herd and len(expected_templates) > 1 and template_name is None:
                    raise HTTPException(status_code=422, detail=ROUND_TARGET_UNREADABLE_DETAIL)
            if herd and confirmed is not None:
                # A round's record is linked to the vaccine it confirms (a
                # combined vial to ET, as its pen review names it).
                chosen_template = round_components_link(confirmed)
                if template_name is not None and template_name != chosen_template:
                    raise HTTPException(status_code=422, detail=SCHEDULE_COMPONENTS_TEMPLATE_DETAIL)
            else:
                chosen_template = template_name or preferred_template_for_target(
                    disease_target, expected_templates
                )
            try:
                template = await validated_template(db, chosen_template, payload.type)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None
            template_name = chosen_template
            if target_is_blank(disease_target):
                # A blank form records the chosen item; it cannot manufacture
                # the other half of a multi-component herd round. health-06: a
                # target the server cannot read is blank too, so the record
                # carries the canonical target every evidence reader reads
                # (the day-20 dose's "Enterotoxaemia (ET) + Tetanus (TT)"
                # counts for TT on the schedule), and the notes keep the
                # entered text.
                if herd:
                    disease_target = (
                        round_components_target(confirmed) if confirmed else None
                    ) or chosen_template
                else:
                    disease_target = canonical_target_for_task(task.title, task.category) or ""
                if entered_target:
                    entered_line = f"Target as entered: {entered_target}"
                    notes = f"{notes}\n{entered_line}" if notes else entered_line
        if is_herd_round(task):
            round_ = await db.get(HealthRound, task.id)
            if round_ is None:
                raise stale_state_conflict(
                    detail="Start the herd round before recording its components"
                )
            try:
                if confirmed is not None:
                    if not set(confirmed) <= set(round_.required_components):
                        raise ValueError("Health evidence must name a required round component")
                    round_components = list(confirmed)
                else:
                    round_components = recorded_components(round_, disease_target, template_name)
                await require_round_targets(
                    db, round_, [animal.id for animal in animals], round_components
                )
            except ValueError as exc:
                raise stale_state_conflict(detail=str(exc)) from None

    # medicine-register: the canonical name of the registered products (or
    # the typed text) replaces the payload's from here on: the template
    # inference, the hfu-10 and health-fu-02 set checks, the ET test, the
    # kid's early ET, the ledger note and the stored record.
    product_name = (
        resolved.product_name if resolved is not None else (payload.product_name or "").strip()
    )
    if template is None:
        template = await inferred_schedule_template(
            db,
            payload.type,
            product_name,
            disease_target,
        )
    template_id = template.id if template is not None else None
    if payload.type == HealthEventType.VACCINE.value and resolved is not None:
        # I28, I29: a vaccination is credited (record_programme_names over
        # its final link, schedule name, product name and target, and the
        # vaccines it confirms) only for what its registered vaccines protect
        # against, and never for a TREATMENT programme. Before any write.
        credited = set(
            record_programme_names(
                linked=template.name if template is not None else None,
                event_type=payload.type,
                schedule_template_name=template_name,
                product_name=product_name,
                disease_target=disease_target,
                programmes=SEEDED_PROGRAMMES,
            )
        ) | set(confirmed or ())
        refusal = vaccine_credit_refusal(resolved.products, credited, SEEDED_PROGRAMMES)
        if refusal is not None:
            raise refusal
    # Each row's hold (design B): from what that goat got, counted from the
    # last dose day; a typed date raises it, an earlier one needs the vet's
    # authority (422 WITHDRAWAL_BELOW_RULE), before any write.
    rows: dict[int | None, RowFacts] = {}
    if resolved is not None:
        rows = apply_typed_withdrawal(
            row_facts(resolved, [animal.id for animal in animals], event_date),
            medicine_inputs,
            event_date,
        )

    next_due_date = payload.next_due_date
    next_due_authority = (payload.next_due_authority or "").strip()
    if (
        payload.type in (HealthEventType.VACCINE.value, HealthEventType.DEWORMING.value)
        and next_due_date is not None
        and not payload.next_due_short_acknowledged
        and (next_due_date - event_date).days
        < next_due_short_gap_days(template.booster_weeks if template is not None else None)
    ):
        # hfu-16: before any write, so a refused set records nothing.
        raise lifecycle_conflict(detail=NEXT_DUE_SHORT_GAP_DETAIL)

    if (
        payload.scope == "bucket"
        and payload.task_id is None
        and product_name
        and not payload.same_day_repeat_acknowledged
    ):
        # hfu-10: under the animal locks (_lock_event_targets), so a set
        # another request recorded first is seen here once it committed and
        # this write waited on its rows. One repeated animal refuses the whole
        # set: the review that listed it is stale.
        repeated = (
            await db.execute(
                select(HealthEvent.id)
                .where(
                    HealthEvent.farm_id == farm.id,
                    HealthEvent.animal_id.in_([animal.id for animal in animals]),
                    HealthEvent.type == payload.type,
                    HealthEvent.date == event_date,
                    _same_product(product_name),
                    live_health_event(),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if repeated is not None:
            raise stale_state_conflict(detail=SAME_DAY_REPEAT_DETAIL)
        if not payload.recent_dose_acknowledged:
            # health-fu-02: under the same locks, an animal with this product
            # recorded within the days around the event date (a set continued
            # another day lists the animals dosed the day before; a set dated
            # back lists those dosed after its date) needs the vet's word that
            # this is a repeat. Refuses the whole set.
            recent = (
                await db.execute(
                    select(HealthEvent.id)
                    .where(
                        _recent_dose_clause(
                            farm.id,
                            [animal.id for animal in animals],
                            payload.type,
                            event_date,
                            product_name,
                        ),
                        live_health_event(),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if recent is not None:
                raise lifecycle_conflict(detail=RECENT_DOSE_DETAIL)

    gives_et = (
        payload.type == HealthEventType.VACCINE.value
        and bool(animals)
        and _record_gives_et(template, round_components, product_name, disease_target)
    )
    # health-fu-03: the animals given ET this close to another ET dose.
    et_repeats: list[tuple[Animal, date]] = []
    if gives_et and not payload.et_repeat_acknowledged:
        # Under the animal locks, so a dose another request recorded first is
        # seen here once it committed. One flagged animal refuses the whole
        # set, before any write, unless the dose was already given
        # (et_repeat_already_given): then it is saved as given and the vet
        # gets a check duty for each flagged animal (after the write).
        et_repeats = await nearest_et_doses(
            db,
            farm.id,
            animals,
            event_date,
            course_booster_due=(
                task.due_date if task is not None and is_pre_kidding_booster_duty(task) else None
            ),
        )
        if et_repeats and not payload.et_repeat_already_given:
            raise et_repeat_refusal([(animal.tag_number, day) for animal, day in et_repeats])

    # medicine-register (design E, I8): every caution each row's given
    # substances raise for its goat, under the same animal locks, after the
    # ET-repeat check and before any write. Each is answered by the drug left
    # out for that goat (omitted_products), the goat left out of the record,
    # or an exact {kind, animal_id} acknowledgement; otherwise 409
    # MEDICINE_CAUTION. A seller's dose and a banned drug already given raise
    # none (the seller's still counts for later spacing and limits).
    exempt = payload.given_before_purchase or payload.prohibited_already_given
    cautions = (
        await medicine_cautions(
            db,
            farm.id,
            animals,
            rows,
            event_type=payload.type,
            exempt=exempt,
            route=record_route(resolved) if resolved is not None else None,
        )
        if rows
        else []
    )
    unanswered = unacknowledged(
        cautions,
        ((ack.kind, ack.animal_id) for ack in payload.medicine_cautions_acknowledged or ()),
    )
    if unanswered:
        raise caution_refusal(unanswered, {animal.id: animal.tag_number for animal in animals})
    tags = {animal.id: animal.tag_number for animal in animals}
    # medicine-fu-01 (pa-22 parts 2-3): an antibiotic, NSAID, tick fever
    # medicine or banned drug already given names the prescribing vet and the
    # prescription (a reserve antibiotic its justification), or says it was
    # already given without them (MISSING: the vet reviews it); before any
    # write, under the same animal locks as the cautions (the Bakrid lot).
    paperwork = (
        await prescription_needs(
            db,
            farm.id,
            animals,
            rows,
            seller=payload.given_before_purchase,
            prohibited_given=payload.prohibited_already_given,
            facts=PrescriptionFacts(
                vet_name=(payload.vet_name or "").strip(),
                prescription_ref=(payload.prescription_ref or "").strip(),
                justification_kind=payload.reserve_justification_kind,
                justification=(payload.reserve_justification or "").strip(),
                prescription_missing=payload.prescription_missing,
            ),
        )
        if rows
        else PrescriptionOutcome({})
    )
    if paperwork.refused:
        raise prescription_refusal(paperwork)
    if payload.prescription_missing and not paperwork.missing:
        raise HTTPException(status_code=422, detail=PRESCRIPTION_MISSING_FLAG_DETAIL)
    # medicine-fu-01 (pa-27 part 2, OD-7): a pen's or batch's acaricide
    # treatment answers the tick question (the medicine check asks it with
    # the same rows), before any write.
    tick_ask = (
        await tick_check_ask(
            db,
            farm.id,
            event_type=payload.type,
            scope=payload.scope,
            bucket=payload.bucket,
            purchase_batch_id=batch_id,
            rows=rows,
            animals=animals,
            exempt=exempt,
            business_day=today(farm.timezone),
        )
        if rows
        else None
    )
    tick_answer = validate_tick_check(tick_ask, payload.tick_check, tags)
    # medicine-fu-01 (pa-22 part 4): each given registered product's dose
    # basis, recomputed from the dose lines the check showed (never the
    # client's), none for a seller's dose or a banned drug already given.
    doses: dict[tuple[int, int], ProductDose] = {}
    if (
        resolved is not None
        and resolved.products
        and payload.type in DOSING_EVENT_TYPES
        and not exempt
    ):
        dose_day = payload.dosed_on or event_date
        doses = doses_from_lines(
            dose_lines(
                resolved,
                animals,
                await latest_weights(db, farm.id, [animal.id for animal in animals], dose_day),
                dose_day,
                {
                    row.animal_id: row.last_dose
                    for row in rows.values()
                    if row.animal_id is not None
                },
                given_earlier(cautions),
            )
        )

    # kidding-litter-and-colostrum (register Q6): the kids whose dose is their
    # early ET course's first dose (no colostral protection stored at their
    # kidding, an ET dose by the closer's evidence rule, below ET's valid
    # window, no live ET dose 14+ days before it), however the record is
    # linked and whatever its scope. Their record is stored with its booster
    # dated 28 days later on the farm protocol, unless a single-animal record
    # gives its own date or the record's date is 14 to 42 days after the dose.
    # Read under the animal locks, before any write.
    early_et = await kid_early_et_first_doses(
        db,
        farm.id,
        animals,
        dose_date=event_date,
        event_type=payload.type,
        template=template,
        template_name=template_name,
        product_name=product_name,
        disease_target=disease_target,
        given_next_due=next_due_date,
        given_authority=next_due_authority,
        per_animal=payload.scope == "animal",
    )

    medicines: dict[int, RowMedicine] = {}
    if resolved is not None:
        for animal in animals:
            row = rows[animal.id]
            left_out = resolved.omitted.get(animal.id, frozenset())
            medicines[animal.id] = RowMedicine(
                substances=row.substances,
                withdrawal_until=row.until,
                withdrawal_rule_until=row.rule_until,
                withdrawal_rule=row.withdrawal.rule if row.withdrawal is not None else None,
                course_days=row.course_days if row.course_days > 1 else None,
                manure_heap_until=row.manure_heap_until,
                medicine_cautions=stored_cautions(
                    cautions, row, prohibited=payload.prohibited_already_given
                ),
                product_links=tuple(
                    (product.id, position, product.id not in left_out)
                    for position, product in enumerate(resolved.products, start=1)
                ),
                prescription_state=paperwork.states.get(animal.id),
                product_doses={
                    product_id: dose
                    for (animal_id, product_id), dose in doses.items()
                    if animal_id == animal.id
                },
            )
    events = await record_health_event(
        db,
        farm,
        animals,
        event_date,
        payload.type,
        product_name,
        disease_target,
        (payload.dose or "").strip(),
        (payload.route or "").strip(),
        (payload.vet_name or "").strip(),
        payload.cost,
        next_due_date,
        template_name,
        template_id,
        next_due_authority,
        (payload.product_lot or "").strip(),
        payload.product_manufactured_on,
        payload.product_expires_on,
        payload.vaccine_valid_until,
        (payload.certificate_number or "").strip(),
        (payload.official_tag_number or "").strip(),
        (payload.administered_by or "").strip(),
        payload.withdrawal_until,
        payload.suspected_scheduled_disease,
        payload.authority_notified_at,
        payload.isolation_started_at,
        notes,
        purchase_batch_id=batch_id,
        created_by_id=user.id,
        # health-06: a suspicion keeps the words entered, though the record
        # may store its duty's canonical target in their place.
        restriction_target=entered_target,
        next_due_overrides={
            animal_id: decided.override
            for animal_id, decided in early_et.items()
            if decided.override is not None
        },
        medicines=medicines,
        withdrawal_authority=(payload.withdrawal_authority or "").strip() or None,
        dosed_on=payload.dosed_on,
        no_medicine_given=payload.no_medicine_given,
        prescription_ref=(payload.prescription_ref or "").strip() or None,
        reserve_justification_kind=payload.reserve_justification_kind,
        reserve_justification=(payload.reserve_justification or "").strip() or None,
    )
    # medicine-fu-01: the tick check of a pen's acaricide treatment (its
    # marked goats and recheck duty), and the vet's review of a record saved
    # without its prescription.
    if tick_ask is not None and tick_answer is not None and events:
        await create_tick_check(
            db,
            farm,
            user,
            tick_ask,
            tick_answer,
            events,
            bucket=payload.bucket,
            batch=batch,
            tags=tags,
        )
    if paperwork.missing and events:
        await add_prescription_review(db, farm.id, events, tags=tags, due=today(farm.timezone))
    if round_ is not None and task is not None and is_void_catch_up_round(task):
        # hfu-09: a void catch-up is credited by its own rule (the one the
        # void decided by), as of the later of the dose's date and its due
        # date: a dose too old to make the animal current is saved, and the
        # duty keeps asking.
        await precredit_round_coverage(
            db,
            await round_cohort_for_task(db, task),
            round_,
            task.category,
            max(event_date, task.due_date),
            credited_at=utcnow(),
            animal_ids=[event.animal_id for event in events if event.animal_id is not None],
        )
    elif round_ is not None:
        await add_round_coverage(db, round_, events, round_components)
    if task is not None and (round_ is None or await round_is_complete(db, round_)):
        await complete_task(db, task, user)
    locked_animals = {animal.id: animal for animal in animals}
    for event in events:
        decided = early_et.get(event.animal_id) if event.animal_id is not None else None
        if decided is None or event.next_due_date is None:
            continue
        # kidding-litter-and-colostrum (register Q6): the booster of a kid's
        # early ET is a duty of its own while the kid is still in its dam's
        # purchase quarantine on the booster's date, however the dose was
        # recorded.
        await schedule_kid_early_et_booster(
            db,
            farm.id,
            locked_animals[decided.animal_id],
            dose_date=event.date,
            booster_on=event.next_due_date,
            breeding_record_id=decided.breeding_record_id,
            on=today(farm.timezone),
        )
    if kidding_dose_ids and events:
        # A dose recorded another way (a round, a camp, the vet's own entry)
        # answers a kid's early ET or a dam's dose owed after kidding; an
        # ET-only answer to her ET + TT leaves her tetanus owed (H06-PARTIAL).
        templates = list((await db.execute(select(VaccineTemplate))).scalars())
        await close_answered_kidding_doses(
            db,
            farm.id,
            [
                (event.animal_id, event.date, frozenset(record_programmes(event, templates)))
                for event in events
                if event.animal_id is not None
            ],
            on=today(farm.timezone),
            except_task_id=linked_task_id,
        )
    other_rounds = [
        locked_tasks[task_id]
        for task_id in crediting_ids
        if task_id in locked_tasks and task_id != linked_task_id
    ]
    if other_rounds and events:
        for finished in await credit_open_rounds(
            db,
            other_rounds,
            sorted({event.animal_id for event in events if event.animal_id is not None}),
            event_date,
            credited_at=utcnow(),
        ):
            await complete_task(db, finished, None)
    if gives_et and events:
        # health-fu-03: her pending pre-kidding ET + TT duties now name this
        # dose ("had ET on ...: ask the vet first"), or drop a batch dose
        # given since ("her batch's ET + Tetanus is due ...: give one dose"),
        # before anyone gives them.
        await refresh_pre_kidding_et_clauses(
            db,
            [locked_tasks[task_id] for task_id in pre_kidding_ids if task_id in locked_tasks],
            on=today(farm.timezone),
        )
        if et_repeats and payload.et_repeat_already_given:
            for animal, other_day in et_repeats:
                await add_et_repeat_vet_check(
                    db,
                    farm.id,
                    animal,
                    dose_day=event_date,
                    other_day=other_day,
                    due=today(farm.timezone),
                )
    outs = []
    names = {product.id: product.name for product in resolved.products} if resolved else {}
    for event in events:
        out = HealthEventOut.model_validate(event)
        out.animal_tag = tags.get(event.animal_id) if event.animal_id is not None else None
        medicine = medicines.get(event.animal_id) if event.animal_id is not None else None
        out.products = [
            product_link_out(
                product_id,
                names[product_id],
                position,
                given,
                medicine.product_doses.get(product_id) if medicine and given else None,
            )
            for product_id, position, given in (medicine.product_links if medicine else ())
        ]
        outs.append(out)
    if payload.suspected_scheduled_disease and events:
        from ..services.notifications.outbox import enqueue_alert

        target = sms_safe_text(payload.disease_target) or "scheduled disease"
        await enqueue_alert(
            db,
            farm.id,
            "MOVEMENT_RESTRICTION",
            f"Herdly: suspected {target} recorded in the health log — "
            "movement restriction placed. Check the restricted animals.",
            f"movement-restriction:health:{events[0].id}",
        )
    return HealthEventMutationOut(root=outs)


@router.post("/events", status_code=201)
async def record_event(
    payload: HealthEventIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    membership: CurrentMembership,
    perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> HealthEventMutationOut:
    """Record an individual event or an exact reviewed bulk target snapshot.

    A durable idempotency key makes retries return the first committed event
    set without re-evaluating mutable bucket/batch membership.

    A kid whose kidding found no colostral ET protection has its first ET
    dose below ET's valid window, or a copy of it less than 14 days later,
    stored with its booster dated 28 days later ("Farm protocol: dam not
    protected"), on any scope and whatever duty the record is linked to,
    unless a single-animal record gives its own next-due date or the
    record's next-due date is 14 to 42 days after the dose. That is the
    kid's early ET course (register Q6): it skips the 2-month ET round, and
    a kid still in its dam's purchase quarantine on the booster date gets a
    booster duty of its own. An ET dose without tetanus that answers a dam's
    "ET + TT after kidding" leaves her a "Tetanus (TT) after kidding"
    (register H06-PARTIAL) unless her tetanus was boosted at kidding.
    """

    async def mutate() -> HealthEventMutationOut:
        return await _record_event_mutation(payload, db, user, farm, membership, perms)

    result = await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/health/events",
        payload=payload,
        path_identity={},
        success_status=201,
        response_type=HealthEventMutationOut,
        mutate=mutate,
    )
    if (
        payload.suspected_scheduled_disease
        and response.headers.get("Idempotency-Replayed") != "true"
    ):
        # Alert hook: a scheduled-disease suspicion places a movement restriction on every targeted
        # animal (record_health_event). Best effort, own session — the committed health write must
        # not fail on it. Replayed idempotent requests skip the fan-out; the day-dedupe would absorb
        # a repeat anyway.
        from ..services.notifications import emit_alert

        # disease_target is worker-enterable free text interpolated into the SMS body and the dedupe
        # payload — URL-ish tokens are neutralized before they reach emit_alert.
        target = sms_safe_text(payload.disease_target) or "scheduled disease"
        await emit_alert(
            farm.id,
            "MOVEMENT_RESTRICTION",
            f"Herdly: suspected {target} recorded in the health log — "
            "movement restriction placed. Check the restricted animals.",
            f"movement-restriction:health:{result.root[0].id}",
        )
    return result


def _creator_may_void(
    events: list[HealthEvent], user: CurrentUser, farm: CurrentFarm, business_day: date
) -> bool:
    """The recorder's own same-day correction (hfu-09): every targeted record
    is theirs, entered on this farm day, and none holds a current medicine
    withdrawal or a scheduled-disease suspicion (those need the owner)."""
    return all(
        event.created_by_id == user.id
        and business_date(event.created_at, farm.timezone) == business_day
        and (event.withdrawal_until is None or event.withdrawal_until < business_day)
        and not event.suspected_scheduled_disease
        for event in events
    )


class _VoidRun(NamedTuple):
    outcome: HealthVoidOutcome
    animals: dict[int, Animal]
    entry_live_count: int | None
    withdrawal_until: date | None


async def _void_core(
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    event_id: int,
    *,
    scope: str,
    ask_again: bool,
    acknowledged: bool,
    reason: str,
) -> _VoidRun:
    """Check, lock and void one record or its whole entry (hfu-09).

    Shared by the void and its preview, which then rolls back. The target
    read is a history read: it sees voided records, to refuse them.
    """
    clicked: HealthEvent | None = None
    if 1 <= event_id <= MAX_INT32_ID:
        clicked = (
            await db.execute(
                select(HealthEvent).where(
                    HealthEvent.id == event_id, HealthEvent.farm_id == farm.id
                )
            )
        ).scalar_one_or_none()
    if clicked is None:
        raise HTTPException(status_code=404, detail="Health record not found")
    if scope == "entry" and clicked.entry_id is None:
        raise HTTPException(status_code=422, detail=HEALTH_VOID_ENTRY_UNAVAILABLE_DETAIL)
    # Discovery read: who and what is targeted. Entry membership, the animal,
    # the creator, the dates and the hold never change; only the void state
    # is read again under the locks below.
    members = (
        list(
            (
                await db.execute(
                    select(HealthEvent)
                    .where(
                        HealthEvent.farm_id == farm.id,
                        HealthEvent.entry_id == clicked.entry_id,
                    )
                    .order_by(HealthEvent.id)
                )
            ).scalars()
        )
        if clicked.entry_id is not None
        else [clicked]
    )
    business_day = today(farm.timezone)
    entry_live = [event for event in members if event.voided_at is None]
    live = entry_live if scope == "entry" else [clicked] if clicked.voided_at is None else []
    if farm.owner_id != user.id and not _creator_may_void(
        live or [clicked], user, farm, business_day
    ):
        note_transient_security_signal("rbac.denied")
        raise HTTPException(status_code=403, detail=HEALTH_VOID_OWNER_ONLY_DETAIL)
    if clicked.voided_at is not None or not live:
        raise lifecycle_conflict(detail=HEALTH_ALREADY_VOIDED_DETAIL)
    withdrawal_until = max(
        (
            event.withdrawal_until
            for event in live
            if event.withdrawal_until is not None and event.withdrawal_until >= business_day
        ),
        default=None,
    )
    if withdrawal_until is not None and not acknowledged:
        raise lifecycle_conflict(detail=WITHDRAWAL_VOID_ACK_DETAIL)
    entry_live_count = len(entry_live) if clicked.entry_id is not None else None

    # Locks: FARM (the manual-duty queue) only when a catch-up round may be
    # issued, then ANIMAL rows ascending, then the records; the round TASK
    # rows and the ledger row follow in void_health_events.
    if ask_again and any(
        event.type == HealthEventType.VACCINE.value and event.animal_id is not None
        for event in live
    ):
        await lock_manual_task_queue(db, farm)
    animal_ids = sorted({event.animal_id for event in live if event.animal_id is not None})
    animals = (
        {
            animal.id: animal
            for animal in (
                await db.execute(
                    select(Animal)
                    .where(Animal.farm_id == farm.id, Animal.id.in_(animal_ids))
                    .order_by(Animal.id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalars()
        }
        if animal_ids
        else {}
    )
    locked = list(
        (
            await db.execute(
                select(HealthEvent)
                .where(
                    HealthEvent.farm_id == farm.id,
                    HealthEvent.id.in_([event.id for event in live]),
                )
                .order_by(HealthEvent.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )
    targets = [event for event in locked if event.voided_at is None]
    if clicked.voided_at is not None or not targets:
        # A concurrent void committed while this one waited.
        raise lifecycle_conflict(detail=HEALTH_ALREADY_VOIDED_DETAIL)
    outcome = await void_health_events(
        db,
        farm,
        user,
        targets,
        animals,
        reason=reason,
        ask_again=ask_again,
        business_day=business_day,
    )
    return _VoidRun(outcome, animals, entry_live_count, withdrawal_until)


def _unasked_out(lines: list[UnaskedDose]) -> list[HealthEventUnaskedOut]:
    return [
        HealthEventUnaskedOut(
            animal_id=line.animal_id,
            animal_tag=line.animal_tag,
            component=line.component,
            reason=line.reason,
        )
        for line in lines
    ]


def _catch_up_out(
    catch_up: CatchUp, animals: dict[int, Animal], *, with_task: bool
) -> HealthVoidCatchUpOut:
    return HealthVoidCatchUpOut(
        task_id=catch_up.task.id if with_task else None,
        components=list(catch_up.components),
        herd_components=list(catch_up.herd_components),
        animal_ids=list(catch_up.animal_ids),
        animal_tags=[
            animals[animal_id].tag_number if animal_id in animals else str(animal_id)
            for animal_id in catch_up.animal_ids
        ],
    )


@router.post("/events/{event_id}/void")
async def void_event(
    event_id: int,
    payload: HealthEventVoidIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    _perms: MANAGE,
    # Required like the feeding void: a replayed void must not re-book the
    # ledger, issue a second catch-up round or close a duty twice.
    idempotency_key: RequiredIdempotencyKey,
) -> HealthEventVoidOut:
    """Void a wrong health record, or its whole submission (hfu-09).

    Append-only: the record stays in the log with ``voided_at``,
    ``voided_by_id`` and ``void_reason``, and no dose, withdrawal, schedule,
    round or chronology reader counts it any more. To correct a record, void
    it and record the right one (before or after the void).

    Needs ``health.manage``, and then the farm owner (any record, any day) or
    the record's creator on the farm day it was entered, for a record with no
    current medicine withdrawal or scheduled-disease suspicion (403
    otherwise). 404 for another farm's record. 409 ``LIFECYCLE_CONFLICT``
    when it is already voided, or when a voided record holds a withdrawal
    through today or later and ``lift_withdrawal_acknowledged`` is not set.
    ``scope`` 'entry' voids every live record of the submission (422 for a
    record without ``entry_id``).

    In one transaction: the coverage the records gave herd rounds is
    removed; an open round re-credits the animal from its live records (a
    same-day twin) or asks again; a closed round stays closed. With
    ``ask_again``, the vaccines a goat now owes and no duty asks go on a
    catch-up round due today (``catch_ups``; ``catch_up_task_id`` is the
    first), and every gap no duty asks is listed in ``unasked`` with its
    reason. A pending vet check about two close ET doses, one of them voided,
    is closed (``vet_checks_closed``). A suspicion's movement restriction
    stays (``restriction_kept_animal_ids``). The entry's expense is voided
    and re-booked for its live records (``ledger_adjusted``) when they still
    add up to it. POST /void-preview shows all of this first.

    A kid's early-ET booster duty whose first dose was voided is skipped and
    follows a surviving copy of that dose (one under 14 days from it, with
    its dated booster). With ``ask_again``, an unprotected kid below ET's
    valid window left with no ET dose gets its early-ET duty again; unticked,
    its ET is listed in ``unasked`` as ASK_AGAIN_OFF. Neither duty is listed
    in the response.
    """

    async def mutate() -> HealthEventVoidOut:
        run = await _void_core(
            db,
            farm,
            user,
            event_id,
            scope=payload.scope,
            ask_again=payload.ask_again,
            acknowledged=payload.lift_withdrawal_acknowledged,
            reason=payload.reason,
        )
        voided_out = []
        for event in run.outcome.voided:
            out = HealthEventOut.model_validate(event)
            animal = run.animals.get(event.animal_id) if event.animal_id is not None else None
            out.animal_tag = animal.tag_number if animal is not None else None
            voided_out.append(out)
        voided_out = await with_event_products(db, farm.id, voided_out)
        catch_ups = [
            _catch_up_out(catch_up, run.animals, with_task=True)
            for catch_up in run.outcome.catch_ups
        ]
        return HealthEventVoidOut(
            voided=voided_out,
            catch_up_task_id=catch_ups[0].task_id if catch_ups else None,
            catch_ups=catch_ups,
            unasked=_unasked_out(run.outcome.unasked),
            vet_checks_closed=[
                HealthVoidClosedDutyOut(
                    task_id=duty.task_id, animal_id=duty.animal_id, animal_tag=duty.animal_tag
                )
                for duty in run.outcome.vet_checks_closed
            ],
            restriction_kept_animal_ids=run.outcome.restriction_kept_animal_ids,
            ledger_adjusted=run.outcome.ledger_adjusted,
            tick_checks_voided=run.outcome.tick_checks_voided,
            tick_duties_closed=run.outcome.tick_duties_closed,
            prescription_reviews_closed=run.outcome.prescription_reviews_closed,
            tick_drug_before=cast("Any", run.outcome.tick_drug_before),
            tick_drug_after=cast("Any", run.outcome.tick_drug_after),
        )

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/health/events/{event_id}/void",
        payload=payload,
        path_identity={"event_id": event_id},
        success_status=200,
        response_type=HealthEventVoidOut,
        mutate=mutate,
    )


@router.post("/events/{event_id}/void-preview")
async def preview_void_event(
    event_id: int,
    payload: HealthEventVoidPreviewIn,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    _perms: MANAGE,
) -> HealthEventVoidPreviewOut:
    """What POST /void would do for this scope, before anyone confirms (hfu-09).

    It runs the void itself, with ``ask_again`` ticked and the withdrawal
    acknowledged, under the same checks, locks and refusals, reads what it
    did, and rolls it all back: nothing is saved. ``unasked_without_ask_again``
    says what the void would report with ``ask_again`` unticked instead of
    putting it on ``catch_ups``. ``withdrawal_until`` is set when the void
    lifts a medicine withdrawal (POST /void then needs
    ``lift_withdrawal_acknowledged``).
    """
    try:
        run = await _void_core(
            db,
            farm,
            user,
            event_id,
            scope=payload.scope,
            ask_again=True,
            acknowledged=True,
            reason="Preview",
        )
        preview = HealthEventVoidPreviewOut(
            scope=payload.scope,
            target_count=len(run.outcome.voided),
            entry_live_count=run.entry_live_count,
            withdrawal_until=run.withdrawal_until,
            catch_ups=[
                _catch_up_out(catch_up, run.animals, with_task=False)
                for catch_up in run.outcome.catch_ups
            ],
            unasked=_unasked_out(run.outcome.unasked),
            unasked_without_ask_again=_unasked_out(run.outcome.unasked_without_ask_again),
            vet_checks_closed=[
                HealthVoidClosedDutyOut(
                    task_id=duty.task_id, animal_id=duty.animal_id, animal_tag=duty.animal_tag
                )
                for duty in run.outcome.vet_checks_closed
            ],
            restriction_kept_animal_ids=run.outcome.restriction_kept_animal_ids,
            ledger_adjusted=run.outcome.ledger_adjusted,
            tick_checks_voided=run.outcome.tick_checks_voided,
            tick_duties_closed=run.outcome.tick_duties_closed,
            prescription_reviews_closed=run.outcome.prescription_reviews_closed,
            tick_drug_before=cast("Any", run.outcome.tick_drug_before),
            tick_drug_after=cast("Any", run.outcome.tick_drug_after),
        )
    finally:
        # Nothing the preview did is kept: the records, coverage, catch-up
        # rounds, closed duties and ledger rows all roll back.
        await db.rollback()
    return preview


@router.get("/schedule/{animal_id}")
async def vaccination_schedule(
    animal_id: int, db: DbSession, farm: CurrentFarm, perms: VIEW
) -> ScheduleOut:
    """Per-animal vaccination schedule computed from seeded templates."""
    animal = await db.get(Animal, animal_id) if 1 <= animal_id <= MAX_INT32_ID else None
    if animal is None or animal.farm_id != farm.id:
        raise HTTPException(status_code=404, detail="Animal not found")
    rows = await vaccination_schedule_for_animal(db, animal)
    return ScheduleOut(
        animal_id=animal.id,
        rows=[
            ScheduleRowOut(
                template_id=row["template"].id,
                template_name=row["template"].name,
                timing_note=row["template"].timing_note,
                first_due=row["first_due"],
                booster_due=row["booster_due"],
                last_done=row["last_done"],
                next_due=row["next_due"],
                status=row["status"],
                programme_tier=row["programme_tier"],
                below_min_age_dose=row["below_min_age_dose"],
            )
            for row in rows
        ],
    )


# ---------------------------------------------------------------------------
# Tick checks (medicine-fu-01, pa-27 part 2, OD-7)
# ---------------------------------------------------------------------------
TICK_CHECK_LIST_DEFAULT_LIMIT = 50
TICK_CHECK_LIST_MAX_LIMIT = 200


def _tick_summary_out(check: TickCheck, task_status: str | None) -> TickCheckSummaryOut:
    return TickCheckSummaryOut(
        id=check.id,
        bucket=check.bucket,
        purchase_batch_id=check.purchase_batch_id,
        treated_on=check.treated_on,
        substances=list(check.substances or ()),
        classes=list(check.classes or ()),
        answer=cast("Any", check.answer),
        recheck_from=check.recheck_from,
        recheck_to=check.recheck_to,
        result=cast("Any", check.result),
        unclear_reason=cast("Any", check.unclear_reason),
        efficacy_percent=float(check.efficacy_percent)
        if check.efficacy_percent is not None
        else None,
        counted_on=check.counted_on,
        voided=check.voided_at is not None,
        task_status=task_status,
    )


async def tick_check_out(
    db: DbSession,
    farm: Farm,
    check: TickCheck,
    user: CurrentUser,
    membership: CurrentMembership,
    perms: set[str],
) -> TickCheckOut:
    """One check with its marked goats (tag, status), duty, window, the
    caller's actions, the goats a NOT_COUNTED recount may pick, the
    correction history and the farm's tick drug."""
    business_day = today(farm.timezone)
    task, follow_ups = await check_tasks(db, farm.id, check)
    goats = await check_goat_rows(db, farm.id, check.id)
    window = recheck_window(check, business_day)
    manage = "health.manage" in perms
    # A closed window still takes a count made inside it, entered late with
    # its own date (P8 step 4); only a window not yet open takes none.
    can_recheck = (
        manage
        and check.voided_at is None
        and check.result is None
        and check.answer in ("COUNTED", "NOT_COUNTED")
        and task is not None
        and task.status == TaskStatus.PENDING.value
        and window in ("OPEN", "CLOSED")
        and await visible_to(db, task, user, farm, membership, perms=perms)
    )
    can_void = (
        manage
        and check.answer == "COUNTED"
        and check.voided_at is None
        and check.result is not None
        and (
            farm.owner_id == user.id
            or (
                check.rechecked_by_id == user.id
                and check.rechecked_at is not None
                and business_date(check.rechecked_at, farm.timezone) == business_day
            )
        )
    )
    pickable = (
        await pickable_goats(db, farm.id, check)
        if check.answer == "NOT_COUNTED" and check.result is None
        else []
    )
    return TickCheckOut(
        id=check.id,
        entry_id=check.entry_id,
        bucket=check.bucket,
        purchase_batch_id=check.purchase_batch_id,
        treated_on=check.treated_on,
        substances=list(check.substances or ()),
        classes=list(check.classes or ()),
        answer=cast("Any", check.answer),
        recheck_from=check.recheck_from,
        recheck_to=check.recheck_to,
        task_id=check.task_id,
        task_status=task.status if task is not None else None,
        result=cast("Any", check.result),
        unclear_reason=cast("Any", check.unclear_reason),
        efficacy_percent=float(check.efficacy_percent)
        if check.efficacy_percent is not None
        else None,
        counted_on=check.counted_on,
        application_ok=check.application_ok,
        rechecked_at=check.rechecked_at,
        rechecked_by_id=check.rechecked_by_id,
        voided_at=check.voided_at,
        void_reason=check.void_reason,
        created_at=check.created_at,
        window=cast("Any", window),
        can_recheck=bool(can_recheck),
        can_void_recheck=bool(can_void),
        goats=[
            TickCheckGoatOut(
                position=goat.position,
                animal_id=goat.animal_id,
                animal_tag=tag,
                health_event_id=goat.health_event_id,
                ticks_before=goat.ticks_before,
                ticks_after=goat.ticks_after,
                departed=goat.departed,
                status=status,
            )
            for goat, tag, status in goats
        ],
        pickable=[
            TickPickableOut(animal_id=animal_id, animal_tag=tag)
            for animal_id, _event_id, tag in pickable
        ],
        audit=[
            TickCheckAuditOut(
                id=row.id,
                action=row.action,
                old_values=dict(row.old_values or {}),
                reason=row.reason,
                actor_id=row.actor_id,
                acted_at=row.acted_at,
            )
            for row in await check_audit(db, check.id)
        ],
        follow_up_task_ids=follow_ups,
        tick_drug=tick_drug_out(await farm_tick_failures(db, farm.id)),
    )


@router.get("/tick-checks")
async def list_tick_checks(
    db: DbSession,
    farm: CurrentFarm,
    _perms: VIEW,
    limit: Annotated[
        int, Query(ge=1, le=TICK_CHECK_LIST_MAX_LIMIT)
    ] = TICK_CHECK_LIST_DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> TickCheckListOut:
    """The farm's tick checks (medicine-fu-01), newest treatment first: the
    pen or batch, treatment day, drugs and classes, the answer, the recheck's
    result and efficacy, and the recheck duty's status. Voided checks stay,
    marked."""
    total = (
        await db.execute(
            select(func.count()).select_from(TickCheck).where(TickCheck.farm_id == farm.id)
        )
    ).scalar_one()
    rows = (
        await db.execute(
            select(TickCheck, Task.status)
            .outerjoin(Task, and_(Task.id == TickCheck.task_id, Task.farm_id == farm.id))
            .where(TickCheck.farm_id == farm.id)
            .order_by(TickCheck.treated_on.desc(), TickCheck.id.desc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return TickCheckListOut(
        checks=[_tick_summary_out(check, status) for check, status in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


async def _tick_check(db: DbSession, farm: Farm, check_id: int) -> TickCheck:
    check = (
        (
            await db.execute(
                select(TickCheck).where(TickCheck.id == check_id, TickCheck.farm_id == farm.id)
            )
        ).scalar_one_or_none()
        if 1 <= check_id <= MAX_INT32_ID
        else None
    )
    if check is None:
        raise HTTPException(status_code=404, detail="Tick check not found")
    return check


@router.get("/tick-checks/{check_id}")
async def get_tick_check(
    check_id: int,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    membership: CurrentMembership,
    perms: VIEW,
) -> TickCheckOut:
    """One tick check (medicine-fu-01). 404 for another farm's."""
    check = await _tick_check(db, farm, check_id)
    return await tick_check_out(db, farm, check, user, membership, perms)


@router.post("/tick-checks/{check_id}/recheck")
async def recheck_ticks(
    check_id: int,
    payload: TickRecheckIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    membership: CurrentMembership,
    perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> TickCheckOut:
    """The tick recheck (medicine-fu-01, R17): each marked goat's live adult
    ticks (or, for a check counted only after the treatment, 1-5 goats
    picked now), counted between day 5 and day 7 and not after today. The
    verdict: WORKED (down by at least 9 in 10), FAILED (only on a counted
    check, from at least 20 ticks before, once the counts and the label
    application are confirmed: 409 TICK_FAILURE_CONFIRM first), else UNCLEAR
    with its reason. A goat that left the herd is decided from its status and
    takes no count. The save closes the recheck duty (its assignment rule
    applies: 403); a FAILED one re-treats the pen now with the next drug and,
    when that is amitraz and the farm's list has none, the owner buys it. 404
    for another farm's check; 409 for a voided, judged or uncounted-answer
    check or a duty no longer pending; 422 TICK_RECHECK_WINDOW outside the
    window."""
    if not 1 <= check_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail="Tick check not found")

    async def mutate() -> TickCheckOut:
        async def may_close(task: Task) -> bool:
            return await visible_to(
                db, task, user, farm, membership, perms=perms, lock_assignee=True
            )

        check = await record_tick_recheck(db, farm, user, check_id, payload, may_close=may_close)
        return await tick_check_out(db, farm, check, user, membership, perms)

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/health/tick-checks/{check_id}/recheck",
        payload=payload,
        path_identity={"check_id": check_id},
        success_status=200,
        response_type=TickCheckOut,
        mutate=mutate,
    )


@router.post("/tick-checks/{check_id}/recheck/void")
async def void_tick_recheck_route(
    check_id: int,
    payload: TickRecheckVoidIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    membership: CurrentMembership,
    perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> TickCheckOut:
    """Void a wrong recheck result (medicine-fu-01, R20): the farm owner, or
    whoever saved the recheck on the same farm day (403 otherwise), with a
    reason kept in the check's append-only audit; a counted check only (409).
    The result is cleared, the re-treat and buy duties it created are
    skipped, the farm's tick drug is read again, and an optional replacement
    recount is judged at once by the same rules. The treatment record and its
    hold are never touched."""
    if not 1 <= check_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail="Tick check not found")

    async def mutate() -> TickCheckOut:
        check = await void_tick_recheck(
            db, farm, user, check_id, payload.reason, payload.replacement
        )
        return await tick_check_out(db, farm, check, user, membership, perms)

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/health/tick-checks/{check_id}/recheck/void",
        payload=payload,
        path_identity={"check_id": check_id},
        success_status=200,
        response_type=TickCheckOut,
        mutate=mutate,
    )
