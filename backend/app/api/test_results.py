"""Quarantine and herd test samples and results (quarantine-v2 round B).

* ``GET /api/health/test-results?task_id=``: what a sample duty asks for and
  what was recorded through it (``&on=``: for a sample taken that day);
  ``?animal_id=``: one goat's live samples; ``?waiting=true``: every sample of
  the farm still waiting for a result (IR38).
* ``POST /api/health/test-results/samples``: the samples form of one duty.
* ``POST /api/health/test-results/samples/{id}/results``: results entered on a
  sample (one live result per test).
* ``POST /api/health/test-results/results/{id}/void``: a result corrected
  (the owner, or the recorder on the same farm day); enter the right one on
  the same sample.
* ``POST /api/health/test-results/samples/{id}/void``: a sample with no live
  result voided (recorded for the wrong goat).

Each write only stores its facts; the one settle step then works out what the
quarantine still needs (services/quarantine_settle), in the same transaction.

Every mutation takes an Idempotency-Key. 404 for another farm's (or an
unknown) duty, sample or result, with nothing written; 422 for a form that
does not fit; 409 for a stale form or a live result already there.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import CurrentFarm, CurrentUser, DbSession, require_perm
from ..models import (
    Animal,
    AnimalStatus,
    AnimalTestResult,
    AnimalTestSample,
    Bucket,
    Farm,
    Task,
    User,
)
from ..models.quarantine_results import PREGNANCY_SCAN
from ..schemas.common import (
    COMMON_ERROR_RESPONSES,
    MAX_INT32_ID,
    POOL_BEFORE_DRENCH_REQUIRED_REASON,
    SAMPLE_LIST_CHANGED_REASON,
    SAMPLE_NOT_DUE_REASON,
    SAMPLE_TOO_LATE_REASON,
    ReasonedHTTPException,
    lifecycle_conflict,
)
from ..schemas.test_results import (
    ConfirmGestationOut,
    LabResultIn,
    LabResultOut,
    LabResultsPageOut,
    LabSampleOut,
    LateSampleDutyOut,
    ResultsIn,
    ResultsOut,
    ResultVoidOut,
    SampleAskOut,
    SamplesIn,
    SamplesOut,
    VoidIn,
)
from ..services import IdempotencyKey, execute_idempotent
from ..services.quarantine_pregnancy import confirm_below, unconfirmed_scans
from ..services.quarantine_settle import Settled, settle_quarantine
from ..services.quarantine_steps import lock_arrival_group
from ..services.test_results import (
    LATE_DUTY_DAYS,
    SAMPLE_FORM_KEYS,
    VET_VISIT_KEY,
    GoatScore,
    PoolBeforeDrenchError,
    ResultInput,
    SampleAsk,
    SampleConflictError,
    SampleForbiddenError,
    SampleInput,
    SampleInputError,
    SampleListChangedError,
    SampleNotDueError,
    SampleTooLateError,
    asks_not_due,
    goats_of,
    late_duties,
    may_void_result,
    may_void_sample,
    open_asks,
    recent_late_duties,
    record_results,
    record_samples,
    step_asks,
    step_samples,
    visit_put_right_on,
    void_result,
    void_sample,
    waiting_samples,
)
from ..utils import today

router = APIRouter(
    prefix="/api/health/test-results", tags=["health"], responses=COMMON_ERROR_RESPONSES
)
VIEW = Annotated[set[str], Depends(require_perm("health.view"))]
MANAGE = Annotated[set[str], Depends(require_perm("health.manage"))]

_NOT_FOUND = "Duty not found"
_SAMPLE_NOT_FOUND = "Sample not found"
_RESULT_NOT_FOUND = "Result not found"


def _ask_out(ask: SampleAsk, below: Mapping[int, int]) -> SampleAskOut:
    return SampleAskOut(
        animal_id=ask.animal_id,
        tag=ask.tag,
        kind=ask.kind,
        tests=list(ask.tests),
        choices=list(ask.choices),
        optional=list(ask.optional),
        pool_candidates=list(ask.pool_candidates),
        pool_tags=list(ask.pool_tags),
        pool_size=ask.pool_size,
        not_before=ask.not_before,
        not_after=ask.not_after,
        left=ask.left,
        pool_left=list(ask.pool_left),
        drench_on=ask.drench_on,
        confirm_below_day=(below.get(ask.animal_id or 0) if ask.kind == PREGNANCY_SCAN else None),
    )


def _input_refusal(exc: SampleInputError) -> HTTPException:
    """422, with the floor's reason when the sample was too early or too
    late (IR5)."""
    if isinstance(exc, SampleNotDueError):
        params: dict[str, str | int | float | list[str]] = {"tag": exc.tag}
        if exc.earliest is not None:
            params["from"] = exc.earliest.isoformat()
        return ReasonedHTTPException(
            422, detail=str(exc), reason=SAMPLE_NOT_DUE_REASON, params=params
        )
    if isinstance(exc, SampleTooLateError):
        return ReasonedHTTPException(
            422,
            detail=str(exc),
            reason=SAMPLE_TOO_LATE_REASON,
            params={"until": exc.until.isoformat()},
        )
    if isinstance(exc, PoolBeforeDrenchError):
        return ReasonedHTTPException(
            422, detail=str(exc), reason=POOL_BEFORE_DRENCH_REQUIRED_REASON
        )
    return HTTPException(status_code=422, detail=str(exc))


def _conflict(exc: SampleConflictError) -> HTTPException:
    """409; a changed list names the goats it no longer asks (RFC 9110
    15.5.10: enough for the user to resolve it)."""
    if isinstance(exc, SampleListChangedError):
        return lifecycle_conflict(
            detail=str(exc), reason=SAMPLE_LIST_CHANGED_REASON, params={"tags": exc.tags}
        )
    return lifecycle_conflict(detail=str(exc))


async def _settle(db: AsyncSession, farm: Farm, user: User, animal_ids: Collection[int]) -> Settled:
    """The one settle step, for the goats a write was about."""
    settled = await settle_quarantine(
        db, farm.id, day=today(farm.timezone), actor_id=user.id, animal_ids=animal_ids
    )
    await db.flush()
    return settled


async def _to_confirm(
    db: AsyncSession, farm: Farm, samples: Collection[AnimalTestSample]
) -> list[ConfirmGestationOut]:
    """The scans just saved whose gestation day must be confirmed (IR40)."""
    scans = [
        sample
        for sample in samples
        if sample.kind == PREGNANCY_SCAN and sample.animal_id is not None
    ]
    if not scans:
        return []
    unsure = await unconfirmed_scans(db, farm.id, [sample.animal_id or 0 for sample in scans])
    shown: list[ConfirmGestationOut] = []
    for sample in scans:
        scan = unsure.get(sample.animal_id or 0)
        if scan is None or scan.sample_id != sample.id or scan.gestation_day is None:
            continue
        below = await confirm_below(db, farm.id, [sample.animal_id or 0], sample.sampled_on)
        doe = await db.get(Animal, sample.animal_id)
        shown.append(
            ConfirmGestationOut(
                animal_id=sample.animal_id or 0,
                animal_tag=doe.tag_number if doe is not None else "",
                result_id=scan.result_id,
                gestation_day=scan.gestation_day,
                confirm_below_day=below.get(sample.animal_id or 0, scan.gestation_day + 1),
            )
        )
    return shown


async def _samples_out(
    db: AsyncSession,
    farm: Farm,
    user: User,
    samples: list[AnimalTestSample],
    *,
    manage: bool,
) -> list[LabSampleOut]:
    if not samples:
        return []
    ids = [sample.id for sample in samples]
    results: dict[int, list[AnimalTestResult]] = {}
    for result in (
        await db.execute(
            select(AnimalTestResult)
            .where(AnimalTestResult.farm_id == farm.id, AnimalTestResult.sample_id.in_(ids))
            .order_by(AnimalTestResult.id)
        )
    ).scalars():
        results.setdefault(result.sample_id, []).append(result)
    tags = {
        int(animal_id): str(tag)
        for animal_id, tag in (
            await db.execute(
                select(Animal.id, Animal.tag_number).where(
                    Animal.farm_id == farm.id,
                    Animal.id.in_(
                        sorted({s.animal_id for s in samples if s.animal_id is not None}) or [0]
                    ),
                )
            )
        ).all()
    }
    day = today(farm.timezone)
    out: list[LabSampleOut] = []
    for sample in samples:
        own = results.get(sample.id, [])
        item = LabSampleOut.model_validate(sample)
        item.animal_tag = tags.get(sample.animal_id) if sample.animal_id is not None else None
        item.results = [
            LabResultOut.model_validate(result).model_copy(
                update={
                    "can_void": manage
                    and result.voided_at is None
                    and may_void_result(result, farm=farm, user=user, today_=day)
                }
            )
            for result in own
        ]
        item.can_void = (
            manage
            and sample.voided_at is None
            and not any(result.voided_at is None for result in own)
            and may_void_sample(sample, farm=farm, user=user, today_=day)
        )
        out.append(item)
    open_scans = {
        item.id: item
        for item in out
        if item.kind == PREGNANCY_SCAN
        and item.voided_at is None
        and item.no_sample_reason is None
        and not any(result.voided_at is None for result in item.results)
    }
    for item in open_scans.values():
        below = await confirm_below(db, farm.id, [item.animal_id or 0], item.sampled_on)
        item.confirm_below_day = below.get(item.animal_id or 0)
    return out


async def _farm_task(db: AsyncSession, farm: Farm, task_id: int, *, lock: bool) -> Task:
    if not 1 <= task_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    statement = select(Task).where(Task.farm_id == farm.id, Task.id == task_id)
    if lock:
        statement = statement.with_for_update()
    task = (await db.execute(statement)).scalar_one_or_none()
    if task is None or (task.title_key or "") not in SAMPLE_FORM_KEYS:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return task


@router.get("")
async def test_results_page(
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: VIEW,
    task_id: Annotated[int | None, Query(ge=1)] = None,
    animal_id: Annotated[int | None, Query(ge=1)] = None,
    waiting: Annotated[bool, Query()] = False,
    on: Annotated[date | None, Query()] = None,
) -> LabResultsPageOut:
    """What a sample duty asks for (its open asks) and its samples, for a
    sample taken on ``on`` (a goat that left since is offered, never waited
    for); one goat's live samples; or, ``waiting``, every sample of the farm
    still at the laboratory, whatever became of its duty, goat or batch.
    Another farm's or an unknown id: 404."""
    manage = "health.manage" in perms
    if (task_id is not None) + (animal_id is not None) + waiting != 1:
        raise HTTPException(status_code=422, detail="Give task_id, animal_id or waiting=true")
    if waiting:
        found = await waiting_samples(db, farm.id)
        since = today(farm.timezone) - timedelta(days=LATE_DUTY_DAYS)
        return LabResultsPageOut(
            samples=await _samples_out(db, farm, user, found, manage=manage),
            late_duties=[
                LateSampleDutyOut(
                    task_id=late.task.id,
                    title_key=late.task.title_key,
                    title=late.task.title,
                    title_args=dict(late.task.title_args or {}),
                    due_date=late.task.due_date,
                    until=late.until,
                )
                for late in await recent_late_duties(db, farm.id, since)
            ],
        )
    if task_id is not None:
        task = await _farm_task(db, farm, task_id, lock=False)
        closed = (await late_duties(db, farm.id, [task])).get(task.id)
        late_until = closed.until if closed is not None else None
        taken = max(on, date(1900, 1, 1)) if on is not None else late_until
        day = taken or max(today(farm.timezone), task.due_date)
        asks = await step_asks(db, task, day, there_on=taken)
        later = await asks_not_due(db, task, day)
        samples = await step_samples(db, task)
        does = [ask.animal_id for ask in asks if ask.kind == PREGNANCY_SCAN and ask.animal_id]
        below = await confirm_below(db, farm.id, does, day)
        firsts = [ask.not_before for ask in (*asks, *later) if ask.not_before is not None]
        return LabResultsPageOut(
            task_id=task.id,
            task_status=task.status,
            title_key=task.title_key,
            purchase_batch_id=task.purchase_batch_id,
            asks=[_ask_out(ask, below) for ask in asks],
            open_asks=[_ask_out(ask, below) for ask in open_asks(asks, samples)],
            on=day,
            not_due=[_ask_out(ask, below) for ask in later],
            first_day=min(firsts) if firsts else None,
            visit_on=await visit_put_right_on(db, task),
            late_until=late_until,
            needs_sexes_apart=task.title_key == VET_VISIT_KEY,
            samples=await _samples_out(db, farm, user, samples, manage=manage),
        )
    if animal_id is None or animal_id > MAX_INT32_ID:
        raise HTTPException(status_code=404, detail="Animal not found")
    animal = (
        await db.execute(select(Animal).where(Animal.farm_id == farm.id, Animal.id == animal_id))
    ).scalar_one_or_none()
    if animal is None:
        raise HTTPException(status_code=404, detail="Animal not found")
    samples = list(
        (
            await db.execute(
                select(AnimalTestSample)
                .where(
                    AnimalTestSample.farm_id == farm.id,
                    AnimalTestSample.animal_id == animal.id,
                    AnimalTestSample.voided_at.is_(None),
                )
                .order_by(AnimalTestSample.sampled_on.desc(), AnimalTestSample.id.desc())
                .limit(200)
            )
        ).scalars()
    )
    return LabResultsPageOut(samples=await _samples_out(db, farm, user, samples, manage=manage))


async def _lock_for_task(
    db: AsyncSession, farm: Farm, task_id: int, animal_ids: Collection[int]
) -> None:
    """Lock order (R89, IR36): the goats of the duty's arrival group, the
    duty's own goat and those the form names, in ascending id; the ward and its
    batches; the duty row is locked after."""
    row = (
        await db.execute(
            select(Task.purchase_batch_id, Task.animal_id).where(
                Task.farm_id == farm.id, Task.id == task_id
            )
        )
    ).first()
    if row is None:
        return
    batch_id, animal_id = row
    also = {*animal_ids, *([int(animal_id)] if animal_id is not None else [])}
    await lock_arrival_group(
        db, farm.id, int(batch_id) if batch_id is not None else None, also=also
    )


def _result_input(data: LabResultIn) -> ResultInput:
    return ResultInput(
        test=data.test,
        result=data.result,
        resulted_on=data.resulted_on,
        fec_method=data.fec_method,
        multiplication_factor=data.multiplication_factor,
        eggs_counted=data.eggs_counted,
        strongyle_epg=data.strongyle_epg,
        nematodirus_epg=data.nematodirus_epg,
        trichuris_epg=data.trichuris_epg,
        moniezia_epg=data.moniezia_epg,
        amphistome_epg=data.amphistome_epg,
        fasciola_epg=data.fasciola_epg,
        opg=data.opg,
        sedimentation_done=data.sedimentation_done,
        scan_route=data.scan_route,
        gestation_day=data.gestation_day,
        kid_count=data.kid_count,
        gestation_confirmed=data.gestation_confirmed,
        smear_organism=data.smear_organism,
        lab_reference=data.lab_reference,
        note=data.note,
    )


@router.post("/samples")
async def record_samples_route(
    payload: SamplesIn,
    response: Response,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> SamplesOut:
    """The samples form of one sample duty (see the module docstring). Every
    row is saved; one that conflicts with the goat's records is saved with
    its note (``notes``) and a duty. The duty closes once every goat it asks
    is sampled or marked 'no sample today'."""

    async def mutate() -> SamplesOut:
        named = {goat for row in payload.rows for goat in (row.animal_id, *row.pool_animal_ids)}
        await _lock_for_task(db, farm, payload.task_id, {goat for goat in named if goat})
        task = await _farm_task(db, farm, payload.task_id, lock=True)
        business_day = today(farm.timezone)
        rows = [
            SampleInput(
                animal_id=row.animal_id,
                kind=row.kind,
                tests=list(row.tests),
                pot_number=row.pot_number,
                pool_animal_ids=list(row.pool_animal_ids),
                stored_frozen=row.stored_frozen,
                no_sample_reason=row.no_sample_reason,
                taken_before_drench=row.taken_before_drench,
                results=[_result_input(item) for item in row.results],
            )
            for row in payload.rows
        ]
        scores = [
            GoatScore(
                score.animal_id,
                score.famacha,
                float(score.bcs) if score.bcs is not None else None,
            )
            for score in payload.scores
        ]
        if len({score.animal_id for score in payload.scores}) != len(payload.scores):
            raise HTTPException(status_code=422, detail="A goat is scored twice")
        if payload.scores:
            batch_goats = {
                int(animal_id)
                for animal_id in (
                    await db.execute(
                        select(Animal.id).where(
                            Animal.farm_id == farm.id,
                            Animal.purchase_batch_id == task.purchase_batch_id,
                        )
                    )
                ).scalars()
            }
            if (
                task.title_key != VET_VISIT_KEY
                or not {score.animal_id for score in scores} <= batch_goats
            ):
                raise HTTPException(
                    status_code=422,
                    detail="Scores belong to the day-30 vet visit, for goats of its batch",
                )
        try:
            outcome = await record_samples(
                db,
                farm,
                task,
                user,
                sampled_on=payload.sampled_on,
                rows=rows,
                sexes_apart=payload.sexes_apart,
                scores=scores,
                business_day=business_day,
            )
        except SampleInputError as exc:
            await db.rollback()
            raise _input_refusal(exc) from None
        except SampleForbiddenError as exc:
            await db.rollback()
            raise HTTPException(status_code=403, detail=str(exc)) from None
        except SampleConflictError as exc:
            await db.rollback()
            raise _conflict(exc) from None
        asked = await step_asks(db, task, max(business_day, task.due_date))
        settled = await _settle(
            db,
            farm,
            user,
            {*goats_of(outcome.samples), *(ask.animal_id for ask in asked if ask.animal_id)},
        )
        return SamplesOut(
            task_id=task.id,
            task_status=task.status,
            samples=await _samples_out(db, farm, user, outcome.samples, manage=True),
            notes={str(key): value for key, value in outcome.notes.items()},
            created_task_ids=sorted(set(settled.created)),
            confirm_gestation=await _to_confirm(db, farm, outcome.samples),
        )

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/health/test-results/samples",
        payload=payload,
        path_identity={},
        success_status=200,
        response_type=SamplesOut,
        mutate=mutate,
    )


async def _farm_sample(db: AsyncSession, farm: Farm, sample_id: int) -> AnimalTestSample:
    if not 1 <= sample_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail=_SAMPLE_NOT_FOUND)
    sample = (
        await db.execute(
            select(AnimalTestSample).where(
                AnimalTestSample.farm_id == farm.id, AnimalTestSample.id == sample_id
            )
        )
    ).scalar_one_or_none()
    if sample is None:
        raise HTTPException(status_code=404, detail=_SAMPLE_NOT_FOUND)
    return sample


async def _lock_for_sample(db: AsyncSession, farm: Farm, sample: AnimalTestSample) -> list[int]:
    """Lock order (R89, IR36): the goats the sample names and, while hers is
    in the shed, her arrival group, in ascending id; the ward and its batches;
    the sample and result rows are locked after. Returns the sample's goats."""
    goats = goats_of([sample])
    batch_id = sample.purchase_batch_id
    if batch_id is None and sample.animal_id is not None:
        batch_id = (
            await db.execute(
                select(Animal.purchase_batch_id).where(
                    Animal.farm_id == farm.id,
                    Animal.id == sample.animal_id,
                    Animal.current_bucket == Bucket.QUARANTINE.value,
                    Animal.status == AnimalStatus.ACTIVE.value,
                )
            )
        ).scalar_one_or_none()
    await lock_arrival_group(
        db, farm.id, int(batch_id) if batch_id is not None else None, also=goats
    )
    return goats


@router.post("/samples/{sample_id}/results")
async def record_results_route(
    sample_id: int,
    payload: ResultsIn,
    response: Response,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> ResultsOut:
    """Results entered on a live sample."""

    async def mutate() -> ResultsOut:
        sample = await _farm_sample(db, farm, sample_id)
        goats = await _lock_for_sample(db, farm, sample)
        sample = (
            await db.execute(
                select(AnimalTestSample)
                .where(AnimalTestSample.farm_id == farm.id, AnimalTestSample.id == sample_id)
                .with_for_update()
            )
        ).scalar_one()
        try:
            await record_results(
                db,
                sample,
                user,
                [_result_input(item) for item in payload.results],
                business_day=today(farm.timezone),
            )
        except SampleInputError as exc:
            await db.rollback()
            raise _input_refusal(exc) from None
        except SampleConflictError as exc:
            await db.rollback()
            raise _conflict(exc) from None
        settled = await _settle(db, farm, user, goats)
        (shown,) = await _samples_out(db, farm, user, [sample], manage=True)
        return ResultsOut(
            sample=shown,
            created_task_ids=sorted(set(settled.created)),
            confirm_gestation=await _to_confirm(db, farm, [sample]),
        )

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/health/test-results/samples/{sample_id}/results",
        payload=payload,
        path_identity={"sample_id": sample_id},
        success_status=200,
        response_type=ResultsOut,
        mutate=mutate,
    )


@router.post("/results/{result_id}/void")
async def void_result_route(
    result_id: int,
    payload: VoidIn,
    response: Response,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> ResultVoidOut:
    """A result corrected: the owner, or whoever entered it on the same farm
    day (403 otherwise). What it alone set going is undone."""

    async def mutate() -> ResultVoidOut:
        if not 1 <= result_id <= MAX_INT32_ID:
            raise HTTPException(status_code=404, detail=_RESULT_NOT_FOUND)
        found = (
            await db.execute(
                select(AnimalTestResult.sample_id).where(
                    AnimalTestResult.farm_id == farm.id, AnimalTestResult.id == result_id
                )
            )
        ).scalar_one_or_none()
        if found is None:
            raise HTTPException(status_code=404, detail=_RESULT_NOT_FOUND)
        sample = await _farm_sample(db, farm, int(found))
        goats = await _lock_for_sample(db, farm, sample)
        result = (
            await db.execute(
                select(AnimalTestResult)
                .where(AnimalTestResult.farm_id == farm.id, AnimalTestResult.id == result_id)
                .with_for_update()
            )
        ).scalar_one()
        if not may_void_result(result, farm=farm, user=user, today_=today(farm.timezone)):
            raise HTTPException(
                status_code=403,
                detail="Only the owner, or whoever entered the result today, can correct it",
            )
        try:
            await void_result(db, result, user, payload.reason)
        except SampleConflictError as exc:
            await db.rollback()
            raise _conflict(exc) from None
        settled = await _settle(db, farm, user, goats)
        return ResultVoidOut(
            result=LabResultOut.model_validate(result), skipped_task_ids=sorted(settled.closed)
        )

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/health/test-results/results/{result_id}/void",
        payload=payload,
        path_identity={"result_id": result_id},
        success_status=200,
        response_type=ResultVoidOut,
        mutate=mutate,
    )


@router.post("/samples/{sample_id}/void")
async def void_sample_route(
    sample_id: int,
    payload: VoidIn,
    response: Response,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> LabSampleOut:
    """A sample with no live result voided (the owner, or its recorder the
    same farm day; 403 otherwise). The ask it answered stands again: on its own
    duty while that is still open, else by a 'sample again' of the settle step
    (unless the goat was sampled since, or nothing asks for it any more)."""

    async def mutate() -> LabSampleOut:
        sample = await _farm_sample(db, farm, sample_id)
        goats = await _lock_for_sample(db, farm, sample)
        sample = (
            await db.execute(
                select(AnimalTestSample)
                .where(AnimalTestSample.farm_id == farm.id, AnimalTestSample.id == sample_id)
                .with_for_update()
            )
        ).scalar_one()
        day = today(farm.timezone)
        if not may_void_sample(sample, farm=farm, user=user, today_=day):
            raise HTTPException(
                status_code=403,
                detail="Only the owner, or whoever recorded the sample today, can void it",
            )
        try:
            await void_sample(db, sample, user, payload.reason)
        except SampleConflictError as exc:
            await db.rollback()
            raise _conflict(exc) from None
        await _settle(db, farm, user, goats)
        (shown,) = await _samples_out(db, farm, user, [sample], manage=True)
        return shown

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/health/test-results/samples/{sample_id}/void",
        payload=payload,
        path_identity={"sample_id": sample_id},
        success_status=200,
        response_type=LabSampleOut,
        mutate=mutate,
    )
