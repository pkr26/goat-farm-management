"""The quarantine ward's batch work (quarantine-v2 round B).

* ``POST /api/quarantine/batches/{id}/arrival-inspection``: the day-1 arrival
  check of every goat of the batch in quarantine (health.manage; the arrival
  duty is the vet's). It closes the arrival duty and sets its findings going
  (services/quarantine_arrival).
* ``POST /api/quarantine/arrival-inspections/{id}/void``: the owner, or the
  recorder on the same farm day, voids a wrong check (R38 (1)).
* ``POST /api/quarantine/inspections/{id}/void`` (repair 1): the same for an
  arrival check or a day-30 visit's answer (a mistaken 'sexes apart: yes'
  stops certifying open scans; the visit goes back for the right answer).
* ``POST /api/quarantine/findings/{id}/clear``: the vet clears a finding with
  a reference (R62).
* ``POST /api/quarantine/steps/{task_id}/leave-out``: the goats a treatment
  step leaves out, with the reason (R58: a kid under the drug label's age) and,
  when they are only put off, the day to ask them again. With that day it also
  takes back a wrong leave-out, on a step that closed because of it too.
* ``GET /api/quarantine/batches/{id}``: the batch's goats, checks, findings,
  samples, bars, investigations and pending steps (round C adds the release
  blocks, the hold and the cohort).

Each write only stores its facts; the one settle step then works out what the
quarantine still needs (services/quarantine_settle), in the same transaction.
Every mutation takes an Idempotency-Key. Another farm's (or an unknown) batch,
check, finding or duty is a 404 with nothing written.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from ..deps import CurrentFarm, CurrentUser, DbSession, require_perm
from ..models import (
    QUARANTINE_STEP_BY_KEY,
    Animal,
    AnimalStatus,
    AnimalTestSample,
    BreedingOutcome,
    BreedingRecord,
    BrucellosisInvestigation,
    Bucket,
    Farm,
    KiddingRecord,
    PurchaseBatch,
    QuarantineFinding,
    QuarantineGoatCheck,
    QuarantineInspection,
    Task,
    TaskStatus,
    User,
)
from ..models.helpers import treated_already
from ..models.quarantine_results import (
    FINDINGS_NEEDING_CLEARANCE,
    INVESTIGATION_OPEN,
    LATE_PREGNANT_FINDING,
)
from ..schemas.common import (
    COMMON_ERROR_RESPONSES,
    MAX_INT32_ID,
    QUARANTINE_LIST_CHANGED_REASON,
    WEIGHT_CONFIRM_REQUIRED_REASON,
    WEIGHT_NOT_CREDIBLE_REASON,
    ReasonedHTTPException,
    lifecycle_conflict,
)
from ..schemas.quarantine import (
    ArrivalInspectionIn,
    ArrivalInspectionOut,
    ArrivalVoidOut,
    BarOut,
    FindingClearIn,
    FindingClearOut,
    FindingOut,
    GoatCheckOut,
    InspectionOut,
    InvestigationOut,
    LeaveOutIn,
    QuarantineBatchOut,
    QuarantineGoatOut,
    QuarantineStepOut,
    StandingLeaveOutOut,
    VoidReasonIn,
)
from ..schemas.test_results import LabSampleOut
from ..services import IdempotencyKey, execute_idempotent
from ..services.bars import live_bars, ward_stays
from ..services.quarantine_arrival import (
    ARRIVAL_KEY,
    ArrivalConflictError,
    ArrivalInputError,
    ArrivalListChangedError,
    GoatArrivalInput,
    WeightConfirmRequiredError,
    WeightNotCredibleError,
    batch_in_the_shed,
    clear_finding,
    last_voided_arrival,
    may_void_inspection,
    record_arrival_inspection,
    void_arrival_inspection,
    void_vet_visit,
)
from ..services.quarantine_settle import Plan, Settled, settle_quarantine
from ..services.quarantine_steps import (
    goats_left_since,
    lock_quarantine,
    pending_ward_steps,
    quarantine_dob,
    task_sources,
)
from ..services.test_evidence import johnes_state, load_samples
from ..services.test_results import TREATMENT_STEP_SUBSTANCES, in_brucellosis_cohort
from ..utils import today
from ._shared import task_action_url, task_treatment_record_url
from .test_results import _samples_out

router = APIRouter(prefix="/api/quarantine", tags=["quarantine"], responses=COMMON_ERROR_RESPONSES)
VIEW = Annotated[set[str], Depends(require_perm("health.view"))]
MANAGE = Annotated[set[str], Depends(require_perm("health.manage"))]

_BATCH_NOT_FOUND = "Purchase batch not found"
# A treatment is put off for days, never for good: the round it belongs to.
_AGAIN_WITHIN_DAYS = 60


async def _farm_batch(db: AsyncSession, farm: Farm, batch_id: int) -> PurchaseBatch:
    if not 1 <= batch_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail=_BATCH_NOT_FOUND)
    statement = select(PurchaseBatch).where(
        PurchaseBatch.farm_id == farm.id, PurchaseBatch.id == batch_id
    )
    batch = (await db.execute(statement)).scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=404, detail=_BATCH_NOT_FOUND)
    return batch


async def _lock_goats(
    db: AsyncSession, farm: Farm, batch_id: int | None, also: Collection[int] = ()
) -> list[Animal]:
    """R89, IR36: the batch's goats (every one of them, wherever they are now)
    and those of ``also`` in ascending id, then the ward and its batches."""
    goats = list(
        (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == farm.id,
                    (Animal.purchase_batch_id == (batch_id or 0))
                    | Animal.id.in_(sorted(set(also)) or [0]),
                )
                .order_by(Animal.id)
                .with_for_update()
            )
        ).scalars()
    )
    await lock_quarantine(db, farm.id, batch_id)
    return goats


async def _settle(
    db: AsyncSession,
    farm: Farm,
    user: User,
    animal_ids: Collection[int],
    *,
    plan: Plan = "DOSES",
) -> Settled:
    """The one settle step, for the goats a write was about."""
    settled = await settle_quarantine(
        db, farm.id, day=today(farm.timezone), actor_id=user.id, animal_ids=animal_ids, plan=plan
    )
    await db.flush()
    return settled


def _arrival_conflict(exc: ArrivalConflictError) -> HTTPException:
    if isinstance(exc, ArrivalListChangedError):
        return lifecycle_conflict(
            detail=str(exc),
            reason=QUARANTINE_LIST_CHANGED_REASON,
            params={"left": exc.left, "joined": exc.joined},
        )
    return lifecycle_conflict(detail=str(exc))


def _finding_out(finding: QuarantineFinding, tag: str | None) -> FindingOut:
    out = FindingOut.model_validate(finding)
    out.animal_tag = tag
    out.needs_clearance = finding.kind in FINDINGS_NEEDING_CLEARANCE
    return out


async def _inspection_out(
    db: AsyncSession, farm: Farm, user: User, inspection: QuarantineInspection, *, manage: bool
) -> InspectionOut:
    out = InspectionOut.model_validate(inspection)
    out.checks = [
        GoatCheckOut.model_validate(check)
        for check in (
            await db.execute(
                select(QuarantineGoatCheck)
                .where(
                    QuarantineGoatCheck.farm_id == farm.id,
                    QuarantineGoatCheck.inspection_id == inspection.id,
                )
                .order_by(QuarantineGoatCheck.animal_id)
            )
        ).scalars()
    ]
    out.can_void = (
        manage
        and inspection.voided_at is None
        and may_void_inspection(inspection, farm=farm, user=user, today_=today(farm.timezone))
        and await batch_in_the_shed(db, farm.id, inspection.purchase_batch_id)
    )
    return out


def _arrival_refusal(exc: ArrivalInputError) -> HTTPException:
    """422, naming the goat and the weight rule that refused it (IR11)."""
    if isinstance(exc, WeightNotCredibleError):
        return ReasonedHTTPException(
            422,
            detail=str(exc),
            reason=WEIGHT_NOT_CREDIBLE_REASON,
            params={"tag": exc.tag, "cap": exc.cap},
        )
    if isinstance(exc, WeightConfirmRequiredError):
        return ReasonedHTTPException(
            422,
            detail=str(exc),
            reason=WEIGHT_CONFIRM_REQUIRED_REASON,
            params={
                "tag": exc.tag,
                "weight": exc.weight,
                "reference": exc.reference,
                "reference_kind": exc.reference_kind,
            },
        )
    return HTTPException(status_code=422, detail=str(exc))


@router.post("/batches/{batch_id}/arrival-inspection")
async def arrival_inspection(
    batch_id: int,
    payload: ArrivalInspectionIn,
    response: Response,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> ArrivalInspectionOut:
    """The day-1 arrival check (services/quarantine_arrival). 409 when the
    goats named are not exactly the batch's goats in quarantine, or a live
    check exists; 422 for a check that does not fit."""

    async def mutate() -> ArrivalInspectionOut:
        batch = await _farm_batch(db, farm, batch_id)
        business_day = today(farm.timezone)
        inspected_on = payload.inspected_on or business_day
        everyone = await _lock_goats(db, farm, batch_id)
        goats = [
            goat
            for goat in everyone
            if goat.status == AnimalStatus.ACTIVE.value
            and goat.current_bucket == Bucket.QUARANTINE.value
        ]
        left = await goats_left_since(db, farm.id, batch_id, inspected_on)
        task: Task | None = None
        if payload.task_id is not None:
            task = (
                await db.execute(
                    select(Task)
                    .where(Task.farm_id == farm.id, Task.id == payload.task_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if task is None or task.title_key != ARRIVAL_KEY or task.purchase_batch_id != batch.id:
                raise HTTPException(status_code=404, detail="Duty not found")
        if not goats:
            raise lifecycle_conflict(detail="No goat of this batch is in quarantine")
        try:
            outcome = await record_arrival_inspection(
                db,
                farm,
                batch,
                user,
                goats_in_ward=goats,
                goats_left=left,
                task=task,
                inspected_on=inspected_on,
                footbath_done=payload.footbath_done,
                sexes_apart=payload.sexes_apart,
                rows=[
                    GoatArrivalInput(
                        animal_id=row.animal_id,
                        temperature_c=row.temperature_c,
                        weight_kg=row.weight_kg,
                        famacha=row.famacha,
                        bcs=row.bcs,
                        recheck_temperature_c=row.recheck_temperature_c,
                        age_months=row.age_months,
                        nursing_count=row.nursing_count,
                        visibly_late_pregnant=row.visibly_late_pregnant,
                        weight_confirmed=row.weight_confirmed,
                        hold_signs=list(row.hold_signs),
                        findings=list(row.findings),
                        note=row.note,
                    )
                    for row in payload.goats
                ],
                note=payload.note,
                business_day=business_day,
            )
        except ArrivalInputError as exc:
            await db.rollback()
            raise _arrival_refusal(exc) from None
        except ArrivalConflictError as exc:
            await db.rollback()
            raise _arrival_conflict(exc) from None
        settled = await _settle(db, farm, user, [goat.id for goat in everyone])
        tags = {goat.id: goat.tag_number for goat in everyone}
        return ArrivalInspectionOut(
            inspection=await _inspection_out(db, farm, user, outcome.inspection, manage=True),
            findings=[_finding_out(item, tags.get(item.animal_id)) for item in outcome.findings],
            created_task_ids=sorted(set(settled.created)),
        )

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/quarantine/batches/{batch_id}/arrival-inspection",
        payload=payload,
        path_identity={"batch_id": batch_id},
        success_status=200,
        response_type=ArrivalInspectionOut,
        mutate=mutate,
    )


@router.post("/arrival-inspections/{inspection_id}/void")
async def void_arrival(
    inspection_id: int,
    payload: VoidReasonIn,
    response: Response,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> ArrivalVoidOut:
    """R38 (1): the owner, or whoever recorded it on the same farm day (403
    otherwise), voids a wrong arrival check; the steps and duties it alone
    asked for are skipped and a corrected check can be recorded."""

    async def mutate() -> ArrivalVoidOut:
        if not 1 <= inspection_id <= MAX_INT32_ID:
            raise HTTPException(status_code=404, detail="Arrival check not found")
        found = (
            await db.execute(
                select(QuarantineInspection.purchase_batch_id).where(
                    QuarantineInspection.farm_id == farm.id,
                    QuarantineInspection.id == inspection_id,
                    QuarantineInspection.kind == "ARRIVAL",
                )
            )
        ).scalar_one_or_none()
        if found is None:
            raise HTTPException(status_code=404, detail="Arrival check not found")
        goats = await _lock_goats(db, farm, int(found))
        inspection = (
            await db.execute(
                select(QuarantineInspection)
                .where(
                    QuarantineInspection.farm_id == farm.id,
                    QuarantineInspection.id == inspection_id,
                )
                .with_for_update()
            )
        ).scalar_one()
        if not may_void_inspection(inspection, farm=farm, user=user, today_=today(farm.timezone)):
            raise HTTPException(
                status_code=403,
                detail="Only the owner, or whoever recorded the check today, can void it",
            )
        try:
            await void_arrival_inspection(db, farm, inspection, user, payload.reason)
        except ArrivalConflictError as exc:
            await db.rollback()
            raise lifecycle_conflict(detail=str(exc)) from None
        settled = await _settle(db, farm, user, [goat.id for goat in goats])
        return ArrivalVoidOut(
            inspection=await _inspection_out(db, farm, user, inspection, manage=True),
            skipped_task_ids=sorted(set(settled.closed)),
        )

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/quarantine/arrival-inspections/{inspection_id}/void",
        payload=payload,
        path_identity={"inspection_id": inspection_id},
        success_status=200,
        response_type=ArrivalVoidOut,
        mutate=mutate,
    )


@router.post("/inspections/{inspection_id}/void")
async def void_inspection(
    inspection_id: int,
    payload: VoidReasonIn,
    response: Response,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> ArrivalVoidOut:
    """Repair 1 (D8): the owner, or whoever recorded it on the same farm day
    (403 otherwise), voids an arrival check (as the arrival route does) or a
    day-30 visit's answer: it stops certifying open scans, the batch is planned
    again (an untouched goat pox catch-up it booked closes), and the visit goes
    back to be answered again on its own day (repair 5). 409 once no goat of
    the batch is in quarantine."""

    async def mutate() -> ArrivalVoidOut:
        if not 1 <= inspection_id <= MAX_INT32_ID:
            raise HTTPException(status_code=404, detail="Inspection not found")
        found = (
            await db.execute(
                select(QuarantineInspection.purchase_batch_id).where(
                    QuarantineInspection.farm_id == farm.id,
                    QuarantineInspection.id == inspection_id,
                )
            )
        ).scalar_one_or_none()
        if found is None:
            raise HTTPException(status_code=404, detail="Inspection not found")
        goats = await _lock_goats(db, farm, int(found))
        inspection = (
            await db.execute(
                select(QuarantineInspection)
                .where(
                    QuarantineInspection.farm_id == farm.id,
                    QuarantineInspection.id == inspection_id,
                )
                .with_for_update()
            )
        ).scalar_one()
        if not may_void_inspection(inspection, farm=farm, user=user, today_=today(farm.timezone)):
            raise HTTPException(
                status_code=403,
                detail="Only the owner, or whoever recorded it today, can void it",
            )
        try:
            if inspection.kind == "ARRIVAL":
                await void_arrival_inspection(db, farm, inspection, user, payload.reason)
            else:
                await void_vet_visit(db, farm, inspection, user, payload.reason)
        except ArrivalInputError as exc:
            await db.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except ArrivalConflictError as exc:
            await db.rollback()
            raise lifecycle_conflict(detail=str(exc)) from None
        settled = await _settle(db, farm, user, [goat.id for goat in goats])
        return ArrivalVoidOut(
            inspection=await _inspection_out(db, farm, user, inspection, manage=True),
            skipped_task_ids=sorted(set(settled.closed)),
        )

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/quarantine/inspections/{inspection_id}/void",
        payload=payload,
        path_identity={"inspection_id": inspection_id},
        success_status=200,
        response_type=ArrivalVoidOut,
        mutate=mutate,
    )


@router.post("/findings/{finding_id}/clear")
async def clear_finding_route(
    finding_id: int,
    payload: FindingClearIn,
    response: Response,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> FindingClearOut:
    """R62: the vet clears one finding with a reference and the vet's name;
    the goat's vet duty closes once none of her findings is open."""

    async def mutate() -> FindingClearOut:
        if not 1 <= finding_id <= MAX_INT32_ID:
            raise HTTPException(status_code=404, detail="Finding not found")
        animal_id = (
            await db.execute(
                select(QuarantineFinding.animal_id).where(
                    QuarantineFinding.farm_id == farm.id, QuarantineFinding.id == finding_id
                )
            )
        ).scalar_one_or_none()
        if animal_id is None:
            raise HTTPException(status_code=404, detail="Finding not found")
        (animal,) = await _lock_goats(db, farm, None, [int(animal_id)])
        finding = (
            await db.execute(
                select(QuarantineFinding)
                .where(QuarantineFinding.farm_id == farm.id, QuarantineFinding.id == finding_id)
                .with_for_update()
            )
        ).scalar_one()
        business_day = today(farm.timezone)
        try:
            closed = await clear_finding(
                db,
                farm,
                finding,
                user,
                cleared_on=payload.cleared_on or business_day,
                clearance_kind=payload.clearance_kind,
                reference=payload.reference,
                vet_name=payload.vet_name,
                business_day=business_day,
            )
        except ArrivalInputError as exc:
            await db.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except ArrivalConflictError as exc:
            await db.rollback()
            raise lifecycle_conflict(detail=str(exc)) from None
        # A look that was wrong gives her vaccines back; a healed finding gives
        # no dose.
        settled = await _settle(
            db,
            farm,
            user,
            [animal.id],
            plan="DOSES" if finding.kind == LATE_PREGNANT_FINDING else "NOTHING",
        )
        return FindingClearOut(
            finding=_finding_out(finding, animal.tag_number),
            closed_task_ids=sorted({*closed, *settled.closed}),
        )

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/quarantine/findings/{finding_id}/clear",
        payload=payload,
        path_identity={"finding_id": finding_id},
        success_status=200,
        response_type=FindingClearOut,
        mutate=mutate,
    )


async def _others_were_treated(db: DbSession, task: Task) -> bool:
    """The shed had this treatment, or its repeat, already: the goat this duty
    still names was put off or came late, so leaving her out drops nothing for
    the others."""
    from ..models.medicine_reference import ACARICIDES
    from ..services.quarantine_steps import ward_goats
    from ..services.quarantine_treatments import qualifying_doses, treat_from
    from ..services.quarantine_wants import SKIN_KEYS, SKIN_TREATMENT_KEY, counted

    if task.title_key not in SKIN_KEYS:
        return False
    start = treat_from(task)
    shed = [goat.id for goat in await ward_goats(db, task.farm_id)]
    doses = await qualifying_doses(db, task.farm_id, shed, ACARICIDES, since=start)
    needed = 1 if task.title_key == SKIN_TREATMENT_KEY else 2
    return any(len(counted((dose.day for dose in own), start)) >= needed for own in doses.values())


@router.post("/steps/{task_id}/leave-out")
async def leave_out_route(
    task_id: int,
    payload: LeaveOutIn,
    response: Response,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> QuarantineStepOut:
    """R58: a PENDING treatment step leaves these goats out, with the reason
    recorded (a kid under the drug label's minimum age, the vet's word). For
    the manager or the vet; for the owner alone on a mange or tick-fever
    treatment, and when nobody of the shed would have been treated. The shed's
    repeat asks again about a goat left out of its first treatment, naming this
    reason (R58 (3): two treatments for every goat; services/quarantine_wants).
    ``again_on``: they are only put off, and are asked again on that day on a
    duty of their own. For goats already left out of it, that day (today at the
    earliest) takes the leave-out back, also once the step is finished: it closes
    at once when its every goat was left out."""

    async def mutate() -> QuarantineStepOut:
        if not 1 <= task_id <= MAX_INT32_ID:
            raise HTTPException(status_code=404, detail="Duty not found")
        key = (
            await db.execute(
                select(Task.title_key).where(Task.farm_id == farm.id, Task.id == task_id)
            )
        ).scalar_one_or_none()
        if (key or "") not in TREATMENT_STEP_SUBSTANCES:
            raise HTTPException(status_code=404, detail="Duty not found")
        animals = {goat.id: goat for goat in await _lock_goats(db, farm, None, payload.goats)}
        if set(animals) != set(payload.goats):
            raise HTTPException(status_code=404, detail="Animal not found")
        task = (
            await db.execute(
                select(Task)
                .where(Task.farm_id == farm.id, Task.id == task_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        from ..services.quarantine_treatments import (
            OWNER_LEAVE_OUT_KEYS,
            left_out_ids,
            treatment_listed,
        )

        business_day = today(farm.timezone)
        # Repair 7: a leave-out put right. She is asked again from the day given,
        # today included, whatever became of the duty it was said on.
        taken_back = payload.again_on is not None and set(animals) <= left_out_ids(task)
        if task.status != TaskStatus.PENDING.value and not (
            taken_back
            and await _still_left_out(db, farm, list(animals.values()), task, business_day)
        ):
            raise lifecycle_conflict(detail="This duty is not pending")
        if any(goat.current_bucket != Bucket.QUARANTINE.value for goat in animals.values()):
            raise HTTPException(status_code=422, detail="Only a goat in quarantine is left out")
        first_day = business_day if taken_back else business_day + timedelta(days=1)
        if payload.again_on is not None and not (
            first_day <= payload.again_on <= business_day + timedelta(days=_AGAIN_WITHIN_DAYS)
        ):
            raise HTTPException(
                status_code=422,
                detail="Ask her again on a day after today, within the next "
                f"{_AGAIN_WITHIN_DAYS} days",
            )
        listed = {goat.id for goat in await treatment_listed(db, task)}
        # A goat treated on it already is none to leave out of it.
        listed -= treated_already(task.title_args or {})
        if not set(animals) <= listed:
            raise HTTPException(
                status_code=422, detail="This duty does not list that goat: nothing to leave out"
            )
        if (task.title_key or "") in OWNER_LEAVE_OUT_KEYS and farm.owner_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="Only the owner leaves a goat out of a mange or tick-fever treatment",
            )
        nobody_left = not listed - left_out_ids(task) - set(animals)
        if (
            payload.again_on is None
            and nobody_left
            and farm.owner_id != user.id
            and not await _others_were_treated(db, task)
        ):
            raise HTTPException(
                status_code=403,
                detail="Nobody would be left to treat: only the owner may decide that",
            )
        args = dict(task.title_args or {})
        rows = [item for item in args.get("left_out", []) if isinstance(item, dict)]
        left = [item for item in rows if item.get("animal_id") not in animals]
        earlier = {item.get("animal_id"): item for item in rows}
        for goat in animals.values():
            entry: dict[str, object] = {
                "animal_id": goat.id,
                "tag": goat.tag_number[:50],
                "reason": payload.reason,
                "by_id": user.id,
                "on": business_day.isoformat(),
                # What this answers for her (IR34), whatever the duty says later.
                "causes": task_sources(task),
            }
            if payload.again_on is not None:
                entry["again_on"] = payload.again_on.isoformat()
            if taken_back:
                # Who had left her out, when and why, stays on the duty.
                before = earlier[goat.id]
                entry["causes"] = before.get("causes") or entry["causes"]
                entry["taken_back"] = {name: before.get(name) for name in ("reason", "on", "by_id")}
            left.append(entry)
        args["left_out"] = left
        task.title_args = args
        await _settle(db, farm, user, list(animals), plan="NOTHING")
        return _step_out(task)

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/quarantine/steps/{task_id}/leave-out",
        payload=payload,
        path_identity={"task_id": task_id},
        success_status=200,
        response_type=QuarantineStepOut,
        mutate=mutate,
    )


async def _still_left_out(
    db: AsyncSession, farm: Farm, goats: list[Animal], task: Task, day: date
) -> bool:
    """The leave-outs on this finished duty are the word that stands about them:
    no later decision, dose or duty took its place."""
    from ..services.leave_outs import standing_words

    standing = {
        word.animal_id
        for word in await standing_words(db, farm.id, goats, day=day)
        if word.task_id == task.id and word.again_on is None
    }
    return {goat.id for goat in goats} <= standing


def _step_out(task: Task) -> QuarantineStepOut:
    raw = (task.title_args or {}).get("animal_ids")
    return QuarantineStepOut(
        id=task.id,
        title_key=task.title_key,
        title=task.title,
        category=task.category,
        status=task.status,
        due_date=task.due_date,
        title_args=dict(task.title_args or {}),
        animal_ids=[item for item in raw if isinstance(item, int)] if isinstance(raw, list) else [],
        action_url=task_action_url(task),
        treatment_record_url=task_treatment_record_url(task),
    )


@router.get("/batches/{batch_id}")
async def quarantine_batch(
    batch_id: int,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: VIEW,
) -> QuarantineBatchOut:
    """The batch's goats (in QUARANTINE and released), its live checks,
    findings, samples (the pooled ones apart), bars, open investigations, PENDING
    protocol steps, and the goats somebody left out of a treatment."""
    batch = await _farm_batch(db, farm, batch_id)
    manage = "health.manage" in perms
    goats = list(
        (
            await db.execute(
                select(Animal)
                .where(Animal.farm_id == farm.id, Animal.purchase_batch_id == batch.id)
                .order_by(Animal.id)
                .limit(1000)
            )
        ).scalars()
    )
    ids = [goat.id for goat in goats]
    findings: dict[int, list[QuarantineFinding]] = {}
    for finding in (
        await db.execute(
            select(QuarantineFinding)
            .where(
                QuarantineFinding.farm_id == farm.id,
                QuarantineFinding.purchase_batch_id == batch.id,
                QuarantineFinding.voided_at.is_(None),
            )
            .order_by(QuarantineFinding.id)
        )
    ).scalars():
        findings.setdefault(finding.animal_id, []).append(finding)
    samples = list(
        (
            await db.execute(
                select(AnimalTestSample)
                .where(
                    AnimalTestSample.farm_id == farm.id,
                    AnimalTestSample.voided_at.is_(None),
                    (AnimalTestSample.animal_id.in_(ids or [0]))
                    | (AnimalTestSample.purchase_batch_id == batch.id),
                )
                .order_by(AnimalTestSample.sampled_on, AnimalTestSample.id)
            )
        ).scalars()
    )
    shown = await _samples_out(db, farm, user, samples, manage=manage)
    by_goat: dict[int, list[LabSampleOut]] = {}
    pooled: list[LabSampleOut] = []
    for sample, out in zip(samples, shown, strict=True):
        if sample.animal_id is None:
            pooled.append(out)
        else:
            by_goat.setdefault(sample.animal_id, []).append(out)
    bars = await live_bars(db, farm.id, ids)
    investigations = {
        row.animal_id: row
        for row in (
            await db.execute(
                select(BrucellosisInvestigation).where(
                    BrucellosisInvestigation.farm_id == farm.id,
                    BrucellosisInvestigation.animal_id.in_(ids or [0]),
                    BrucellosisInvestigation.status == INVESTIGATION_OPEN,
                    BrucellosisInvestigation.voided_at.is_(None),
                )
            )
        ).scalars()
    }
    from ..services.brucellosis_case import is_reactor_case

    reactors = {
        animal_id: await is_reactor_case(db, row) for animal_id, row in investigations.items()
    }
    day = today(farm.timezone)
    evidence, _said = await load_samples(db, farm.id, ids, [batch.id])
    stays = await ward_stays(db, farm.id, goats)
    estimates = await _estimated_pregnancies(db, farm, ids)

    def left_on(goat: Animal) -> date | None:
        own = stays.get(goat.id, [])
        return own[-1].end if own else None

    goats_out = [
        QuarantineGoatOut(
            animal_id=goat.id,
            tag=goat.tag_number,
            sex=goat.sex,
            status=goat.status,
            current_bucket=goat.current_bucket,
            age_known=quarantine_dob(goat) is not None,
            estimated_dob=goat.estimated_dob,
            in_brucellosis_cohort=in_brucellosis_cohort(goat, batch, day),
            findings=[_finding_out(item, goat.tag_number) for item in findings.get(goat.id, [])],
            samples=by_goat.get(goat.id, []),
            bars=[
                BarOut(
                    reason=bar.reason, slaughter_only=bar.slaughter_only, placed_on=bar.placed_on
                )
                for bar in bars.get(goat.id, [])
            ],
            investigation=(
                InvestigationOut.model_validate(investigations[goat.id]).model_copy(
                    update={"reactor": reactors.get(goat.id, False)}
                )
                if goat.id in investigations
                else None
            ),
            left_on=left_on(goat),
            johnes_suspect=johnes_state(evidence.get(goat.id, ())).suspect,
            estimated_pregnancy_id=estimates.get(goat.id, (None, None))[0],
            gestation_day=(
                (day - served).days
                if (served := estimates.get(goat.id, (None, None))[1]) is not None
                else None
            ),
        )
        for goat in goats
    ]
    voided = await last_voided_arrival(db, farm.id, batch.id)
    tags = {goat.id: goat.tag_number for goat in goats}
    voided_findings = (
        list(
            (
                await db.execute(
                    select(QuarantineFinding)
                    .where(
                        QuarantineFinding.farm_id == farm.id,
                        QuarantineFinding.inspection_id == voided.id,
                    )
                    .order_by(QuarantineFinding.id)
                )
            ).scalars()
        )
        if voided is not None
        else []
    )
    inspections = [
        await _inspection_out(db, farm, user, inspection, manage=manage)
        for inspection in (
            await db.execute(
                select(QuarantineInspection)
                .where(
                    QuarantineInspection.farm_id == farm.id,
                    QuarantineInspection.purchase_batch_id == batch.id,
                    QuarantineInspection.voided_at.is_(None),
                )
                .order_by(QuarantineInspection.id)
            )
        ).scalars()
    ]
    open_steps = list(
        (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == farm.id,
                    Task.purchase_batch_id == batch.id,
                    Task.status == TaskStatus.PENDING.value,
                    Task.title_key.in_(sorted(QUARANTINE_STEP_BY_KEY)),
                )
                .order_by(Task.due_date, Task.id)
                .limit(300)
            )
        ).scalars()
    )
    if any(
        goat.status == AnimalStatus.ACTIVE.value and goat.current_bucket == Bucket.QUARANTINE.value
        for goat in goats
    ):
        # Repair 4 (R57, R58 (3)): the shed's skin treatment and its repeat
        # list this batch's goats too and hold its release, whichever batch
        # the step is linked to.
        open_steps += await pending_ward_steps(db, farm.id, not_batch_id=batch.id)
        open_steps.sort(key=lambda task: (task.due_date, task.id))
    steps = [_step_out(task) for task in open_steps]
    return QuarantineBatchOut(
        batch_id=batch.id,
        purchase_date=batch.date,
        sex=batch.sex,
        purpose=batch.purpose,
        goats=goats_out,
        inspections=inspections,
        pooled_samples=pooled,
        steps=steps,
        left_out=await _left_out_of(db, farm, batch, goats, day),
        voided_arrival=(
            await _inspection_out(db, farm, user, voided, manage=manage)
            if voided is not None
            else None
        ),
        voided_findings=[_finding_out(item, tags.get(item.animal_id)) for item in voided_findings],
    )


async def _left_out_of(
    db: AsyncSession, farm: Farm, batch: PurchaseBatch, goats: list[Animal], day: date
) -> list[StandingLeaveOutOut]:
    """Repair 7: the goats of this batch in the shed, and the kids born there to
    them, that somebody left out of a treatment for good, whether its duty is
    still open or closed because of it; and any herd goat isolated beside them, who
    has no batch page of her own. From here a wrong one is taken back."""
    from ..services.leave_outs import standing_words

    dam = aliased(Animal)
    batchless = list(
        (
            await db.execute(
                select(Animal)
                .outerjoin(dam, and_(dam.farm_id == Animal.farm_id, dam.id == Animal.dam_id))
                .where(
                    Animal.farm_id == farm.id,
                    Animal.purchase_batch_id.is_(None),
                    Animal.status == AnimalStatus.ACTIVE.value,
                    Animal.current_bucket == Bucket.QUARANTINE.value,
                    or_(dam.purchase_batch_id == batch.id, dam.purchase_batch_id.is_(None)),
                )
                .order_by(Animal.id)
            )
        ).scalars()
    )
    dams = {goat.id for goat in goats}
    own = [
        goat
        for goat in goats
        if goat.status == AnimalStatus.ACTIVE.value
        and goat.current_bucket == Bucket.QUARANTINE.value
    ] + [goat for goat in batchless if goat.dam_id in dams]
    if not own:
        return []
    herd = [goat for goat in batchless if goat.dam_id not in dams]
    return [
        StandingLeaveOutOut(
            animal_id=word.animal_id,
            tag=word.tag,
            task_id=word.task_id,
            title_key=word.key,
            reason=word.reason,
            on=word.on,
            asked_on=word.asked_on,
        )
        for word in await standing_words(db, farm.id, [*own, *herd], day=day)
        if word.again_on is None
    ]


async def _estimated_pregnancies(
    db: AsyncSession, farm: Farm, animal_ids: list[int]
) -> dict[int, tuple[int | None, date | None]]:
    """{doe: (her open pregnancy recorded from an estimate, its service day)}."""
    return {
        int(doe_id): (int(record_id), served)
        for doe_id, record_id, served in (
            await db.execute(
                select(BreedingRecord.doe_id, BreedingRecord.id, BreedingRecord.breeding_date)
                .outerjoin(KiddingRecord, KiddingRecord.breeding_record_id == BreedingRecord.id)
                .where(
                    BreedingRecord.farm_id == farm.id,
                    BreedingRecord.doe_id.in_(animal_ids or [0]),
                    BreedingRecord.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value,
                    BreedingRecord.service_date_estimated.is_(True),
                    KiddingRecord.id.is_(None),
                )
                .order_by(BreedingRecord.id)
            )
        ).all()
    }
