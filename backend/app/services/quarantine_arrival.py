"""The day-1 arrival check of a purchase batch (quarantine-v2 round B; plan
design 9, R2, R3, R28, R38, R43, R46 in part, R58, R61, R62; repair 1: D1,
D2, D8, D11; repair 5).

``record_arrival_inspection`` writes one inspection (the batch's facts: the
footbath after the goats drank and rested, the sexes kept apart) and one row
per goat: temperature and a re-check once cool, FAMACHA, body score, weight
(also her WeightRecord of the day, linked to her row: the check's void removes
it), her own age estimate (correcting her estimated birth date and stamping
``own_age_recorded_on``, R28), kids at foot, visibly late pregnancy, and the
signs that may mean a scheduled disease. A weight over the species cap is
refused naming the goat (WEIGHT_NOT_CREDIBLE); a weight 3 times or a third of
her reference asks for the re-weigh confirmation (WEIGHT_CONFIRM_REQUIRED,
services/weights).

**Which goats** (IR35): every goat of the batch in the shed now; one that was
there on the day of the check and left since may be named, never must be.

It only writes what was seen. What the findings and answers ask for is worked
out by the one settle step the route runs after (services/quarantine_settle):
the shed's skin treatment and the scraping (ticks, lice, itchy crusted skin),
the blood smear (a pale goat or a fever), the vet's visit within 24 hours (a
fever), the vet's look at orf, an abscess, lameness, foot rot or a swollen
testicle (a brucellosis suspect too) until she clears it with a reference, a
scouring kid, a male to pen apart, the footbath that was not done, and the
vet's review of a doe that looks late in pregnancy. That look is a finding of
its own kind (LATE_PREGNANT), so the vet clears a wrong one with a reference;
it never holds a release.

A hot goat breathing fast with no other sign is re-taken once cool: only a
re-take of 40.0 or more counts (R2 (1)). The re-take is that goat's only
(repair 2): a re-take sent for any other goat (no sign at all, or another
sign) is refused naming her, and her first reading stands. The check closes
the batch's arrival duty (with or without its task id). No dose is credited
and no hold is placed here.

``void_arrival_inspection`` (the owner, or the recorder on the same farm day,
R38 (1)) voids it and its findings, restores the age it set, deletes the
weights it wrote and sends the arrival duty back; a corrected check can then be
recorded. The corrected one keeps what the voided one said of a goat that left
since and is not on the form (her row, findings, weight and age), and the vet's
clearance of a finding it repeats. ``void_vet_visit`` voids a day-30 visit's
answer (its sexes-apart answer stops certifying open scans) and sends the visit
back for the right one. Neither is voided once no goat of the batch is in
quarantine: nothing it says can be put right there any more.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Animal,
    AnimalStatus,
    Bucket,
    Farm,
    PurchaseBatch,
    QuarantineFinding,
    QuarantineGoatCheck,
    QuarantineInspection,
    Task,
    TaskStatus,
    User,
    WeightRecord,
)
from ..models.quarantine_results import (
    FEVER_C,
    FINDINGS_NEEDING_CLEARANCE,
    INSPECTION_ARRIVAL,
    INSPECTION_VET_VISIT,
    LATE_PREGNANT_FINDING,
)
from ..models.species import credible_weight_problem
from ..utils import business_date, utcnow
from ._common import _clear_task_rejection
from .chronology import require_animal_event_chronology, require_purchase_before_recorded_facts
from .quarantine_facts import fever_of
from .test_results import FEVER_VET_KEY, FINDING_VET_KEY, SCAN_REVIEW_KEY, VET_VISIT_KEY

ARRIVAL_KEY = "quarantine_arrival_inspection"
ARRIVAL_VOIDED_NOTE = "The arrival check was voided: record it again"
VISIT_VOIDED_NOTE = "The visit's answer was voided: answer it again"
WEIGHT_ARRIVAL_NOTE = "Quarantine arrival check"
_DAYS_PER_MONTH = Decimal("30.4375")


class ArrivalInputError(ValueError):
    """422: the check does not fit the batch."""


class ArrivalConflictError(ValueError):
    """409: the batch changed (a goat left or joined, a check is live)."""


class ArrivalListChangedError(ArrivalConflictError):
    """409 QUARANTINE_LIST_CHANGED: the goats named are not the ones in the
    shed: who left it (or was not there that day), and who is missing."""

    def __init__(self, left: Sequence[str], joined: Sequence[str]) -> None:
        said = []
        if left:
            said.append(f"not in the shed that day: {', '.join(left)}")
        if joined:
            said.append(f"in the shed and not on the form: {', '.join(joined)}")
        super().__init__(
            "The arrival check names every goat of the batch in quarantine (reload the form): "
            + "; ".join(said)
        )
        self.left = list(left)
        self.joined = list(joined)


class WeightNotCredibleError(ArrivalInputError):
    """422 WEIGHT_NOT_CREDIBLE: a goat's weight over the species cap."""

    def __init__(self, tag: str, detail: str, cap: float) -> None:
        super().__init__(f"{tag}: {detail}")
        self.tag = tag
        self.cap = cap


class WeightConfirmRequiredError(ArrivalInputError):
    """422 WEIGHT_CONFIRM_REQUIRED: a weight 3x or a third of her reference,
    kept only when re-weighed and confirmed (``weight_confirmed``)."""

    def __init__(self, tag: str, weight: float, reference: float, reference_kind: str) -> None:
        super().__init__(
            f"{tag}: {weight:g} kg is far from her reference of {reference:g} kg "
            f"({reference_kind.lower().replace('_', ' ')}): weigh her again and confirm"
        )
        self.tag = tag
        self.weight = weight
        self.reference = reference
        self.reference_kind = reference_kind


@dataclass
class GoatArrivalInput:
    animal_id: int
    temperature_c: Decimal
    weight_kg: Decimal
    famacha: int
    bcs: Decimal
    recheck_temperature_c: Decimal | None = None
    age_months: Decimal | None = None
    nursing_count: int | None = None
    visibly_late_pregnant: bool = False
    weight_confirmed: bool = False
    hold_signs: list[str] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    note: str | None = None


@dataclass
class ArrivalOutcome:
    inspection: QuarantineInspection
    checks: list[QuarantineGoatCheck]
    findings: list[QuarantineFinding]


def _breathing_fast_alone(goat: GoatArrivalInput) -> bool:
    """Her only sign is fast breathing (a goat with no sign at all is not
    panting: her fever is no heat stress)."""
    return set(goat.hold_signs) == {"FAST_BREATHING"}


def counted_fever(goat: GoatArrivalInput) -> bool:
    """R2 (1) ('A 40.0 C+ reading with fast breathing alone is re-taken once
    the goat is cool'): a fever counts unless the goat was hot and breathing
    fast with no other sign and her re-take once cool was under 40.0 C
    (repair 2: a goat with no sign, or another sign, keeps her fever)."""
    return fever_of(goat.temperature_c, goat.recheck_temperature_c, goat.hold_signs)[0]


async def live_arrival(
    db: AsyncSession, farm_id: int, batch_id: int
) -> QuarantineInspection | None:
    return (
        await db.execute(
            select(QuarantineInspection).where(
                QuarantineInspection.farm_id == farm_id,
                QuarantineInspection.purchase_batch_id == batch_id,
                QuarantineInspection.kind == INSPECTION_ARRIVAL,
                QuarantineInspection.voided_at.is_(None),
            )
        )
    ).scalar_one_or_none()


async def _check_weight(
    db: AsyncSession, animal: Animal, row: GoatArrivalInput, inspected_on: date
) -> None:
    """IR11: the one cap, the event chronology and the re-weigh question."""
    from ..models.species import GOAT_PROFILE
    from .weights import dosing_weight_problem

    weight = float(row.weight_kg)
    problem = credible_weight_problem(weight)
    if problem is not None:
        raise WeightNotCredibleError(animal.tag_number, problem, GOAT_PROFILE.max_adult_weight_kg)
    try:
        require_animal_event_chronology(animal, inspected_on, "Arrival weight")
    except ValueError as exc:
        raise ArrivalInputError(f"{animal.tag_number}: {exc}") from None
    if row.weight_confirmed:
        return
    question = await dosing_weight_problem(
        db, animal, weight, inspected_on, typed_age_months=row.age_months
    )
    if question is not None:
        raise WeightConfirmRequiredError(
            question.tag, question.weight_kg, question.reference_kg, question.reference_kind
        )


async def record_arrival_inspection(
    db: AsyncSession,
    farm: Farm,
    batch: PurchaseBatch,
    user: User,
    *,
    goats_in_ward: Sequence[Animal],
    goats_left: Sequence[Animal] = (),
    task: Task | None,
    inspected_on: date,
    footbath_done: bool,
    sexes_apart: bool,
    rows: Sequence[GoatArrivalInput],
    note: str | None,
    business_day: date,
) -> ArrivalOutcome:
    """See the module docstring. ``goats_in_ward``: the batch's ACTIVE goats
    in QUARANTINE, locked FOR UPDATE in id order by the caller (then the ward
    and its batch rows); ``goats_left``: those in the shed on ``inspected_on``
    that left it since."""
    if inspected_on > business_day:
        raise ArrivalInputError("inspected_on cannot be in the future for this farm")
    if inspected_on < batch.date:
        raise ArrivalInputError("The arrival check cannot predate the batch's purchase date")
    expected = {animal.id for animal in goats_in_ward}
    given = [row.animal_id for row in rows]
    if len(set(given)) != len(given):
        raise ArrivalInputError("A goat is named twice")
    by_id = {animal.id: animal for animal in (*goats_in_ward, *goats_left)}
    missing = expected - set(given)
    strange = set(given) - set(by_id)
    if missing or strange:
        raise ArrivalListChangedError(
            await _tags(db, farm.id, strange), sorted(by_id[goat].tag_number for goat in missing)
        )
    if await live_arrival(db, farm.id, batch.id) is not None:
        raise ArrivalConflictError(
            "This batch already has an arrival check: void it to record a corrected one"
        )
    for row in rows:
        if len(set(row.hold_signs)) != len(row.hold_signs) or len(set(row.findings)) != len(
            row.findings
        ):
            raise ArrivalInputError("A sign or finding is named twice")
        if row.recheck_temperature_c is not None and row.temperature_c < FEVER_C:
            raise ArrivalInputError(
                f"{by_id[row.animal_id].tag_number}: a re-take is only for a goat at 40.0 C or more"
            )
        if row.recheck_temperature_c is not None and not _breathing_fast_alone(row):
            # R2 (1), P2 (3): the re-take once cool is the heat-stress
            # exception of a hot goat breathing fast with no other sign
            # (repair 2); any other feverish goat's reading stands.
            raise ArrivalInputError(
                f"{by_id[row.animal_id].tag_number}: a re-take once cool is only for a hot goat "
                "breathing fast with no other sign: send her first reading alone"
            )
        if "ORCHITIS" in row.findings and by_id[row.animal_id].sex != "M":
            raise ArrivalInputError(
                f"{by_id[row.animal_id].tag_number}: a swollen testicle is a male's finding"
            )
    for row in sorted(rows, key=lambda item: item.animal_id):
        await _check_weight(db, by_id[row.animal_id], row, inspected_on)
    duty = task
    if duty is None:
        # D10: the check closes the batch's arrival duty, task id or not
        # (locked after the batch row the caller holds).
        duty = (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == farm.id,
                    Task.purchase_batch_id == batch.id,
                    Task.title_key == ARRIVAL_KEY,
                    Task.status == TaskStatus.PENDING.value,
                )
                .order_by(Task.id)
                .limit(1)
                .with_for_update()
            )
        ).scalar_one_or_none()
    before_it = await _last_voided(db, farm.id, batch.id)
    inspection = QuarantineInspection(
        farm_id=farm.id,
        purchase_batch_id=batch.id,
        task_id=duty.id if duty is not None else None,
        kind=INSPECTION_ARRIVAL,
        inspected_on=inspected_on,
        footbath_done=footbath_done,
        sexes_apart=sexes_apart,
        note=(note or "").strip() or None,
        recorded_by_id=user.id,
    )
    db.add(inspection)
    await db.flush()
    checks: list[QuarantineGoatCheck] = []
    findings: list[QuarantineFinding] = []
    weights: list[tuple[Animal, GoatArrivalInput, QuarantineGoatCheck]] = []
    for row in sorted(rows, key=lambda item: item.animal_id):
        animal = by_id[row.animal_id]
        before = animal.estimated_dob
        aged_before = animal.own_age_recorded_on
        after: date | None = None
        if row.age_months is not None and animal.date_of_birth is None:
            after = inspected_on - timedelta(days=int(row.age_months * _DAYS_PER_MONTH))
            if animal.purchase_date is not None and after > animal.purchase_date:
                raise ArrivalInputError(
                    f"{animal.tag_number}'s age makes her born after her purchase"
                )
            try:
                await require_purchase_before_recorded_facts(
                    db, animal, after, field_name="Estimated birth date"
                )
            except ValueError as exc:
                raise ArrivalInputError(str(exc)) from None
            animal.estimated_dob = after
            animal.own_age_recorded_on = inspected_on
        check = QuarantineGoatCheck(
            farm_id=farm.id,
            inspection_id=inspection.id,
            animal_id=animal.id,
            temperature_c=row.temperature_c,
            recheck_temperature_c=row.recheck_temperature_c,
            famacha=row.famacha,
            bcs=row.bcs,
            weight_kg=row.weight_kg,
            weight_confirmed=row.weight_confirmed,
            age_months=row.age_months,
            estimated_dob_before=before if after is not None else None,
            estimated_dob_after=after,
            own_age_recorded_before=aged_before if after is not None else None,
            nursing_count=row.nursing_count,
            visibly_late_pregnant=row.visibly_late_pregnant,
            hold_signs=list(row.hold_signs),
            note=(row.note or "").strip() or None,
        )
        db.add(check)
        checks.append(check)
        weights.append((animal, row, check))
        looks_late = row.visibly_late_pregnant and animal.sex == "F"
        for kind in (*row.findings, *([LATE_PREGNANT_FINDING] if looks_late else [])):
            finding = QuarantineFinding(
                farm_id=farm.id,
                animal_id=animal.id,
                purchase_batch_id=batch.id,
                inspection_id=inspection.id,
                kind=kind,
                found_on=inspected_on,
                recorded_by_id=user.id,
            )
            before_it.keep_clearance(finding)
            db.add(finding)
            findings.append(finding)
    await db.flush()
    for animal, row, check in weights:
        # The cap again at the writer (IR11's census: every weight writer
        # calls credible_weight_problem); _check_weight refused it already.
        if credible_weight_problem(float(row.weight_kg)) is not None:
            raise ArrivalInputError(f"{animal.tag_number}: the weight is not credible")
        db.add(
            WeightRecord(
                farm_id=farm.id,
                animal_id=animal.id,
                date=inspected_on,
                weight_kg=float(row.weight_kg),
                notes=WEIGHT_ARRIVAL_NOTE,
                created_by_id=user.id,
                quarantine_goat_check_id=check.id,
                weight_confirmed=row.weight_confirmed,
            )
        )
    await db.flush()
    carried = await _carry_over(db, inspection, before_it, set(given) | expected)
    checks.extend(carried[0])
    findings.extend(carried[1])
    if (
        duty is not None
        and duty.status == TaskStatus.PENDING.value
        and duty.title_key == ARRIVAL_KEY
        and duty.purchase_batch_id == batch.id
    ):
        duty.status = TaskStatus.DONE.value
        duty.completed_by_id = user.id
        duty.completed_at = utcnow()
        _clear_task_rejection(duty)
    await db.flush()
    return ArrivalOutcome(inspection, checks, findings)


async def _tags(db: AsyncSession, farm_id: int, animal_ids: set[int]) -> list[str]:
    return sorted(
        (
            await db.execute(
                select(Animal.tag_number).where(
                    Animal.farm_id == farm_id, Animal.id.in_(sorted(animal_ids) or [0])
                )
            )
        ).scalars()
    )


@dataclass
class _VoidedCheck:
    """The batch's last voided arrival check, which a corrected one replaces."""

    inspection: QuarantineInspection | None = None
    checks: list[QuarantineGoatCheck] = field(default_factory=list)
    findings: list[QuarantineFinding] = field(default_factory=list)

    def keep_clearance(self, finding: QuarantineFinding) -> None:
        """The vet cleared this very finding: his referenced clearance stands
        on the corrected check (IR34)."""
        for earlier in self.findings:
            if (
                earlier.animal_id == finding.animal_id
                and earlier.kind == finding.kind
                and earlier.cleared_on is not None
                and earlier.cleared_on >= finding.found_on
            ):
                _copy_clearance(earlier, finding)
                return


def _copy_clearance(earlier: QuarantineFinding, finding: QuarantineFinding) -> None:
    finding.cleared_on = earlier.cleared_on
    finding.cleared_by_id = earlier.cleared_by_id
    finding.clearance_kind = earlier.clearance_kind
    finding.clearance_reference = earlier.clearance_reference
    finding.vet_name = earlier.vet_name


async def _last_voided(db: AsyncSession, farm_id: int, batch_id: int) -> _VoidedCheck:
    inspection = await last_voided_arrival(db, farm_id, batch_id)
    if inspection is None:
        return _VoidedCheck()
    checks = list(
        (
            await db.execute(
                select(QuarantineGoatCheck)
                .where(
                    QuarantineGoatCheck.farm_id == farm_id,
                    QuarantineGoatCheck.inspection_id == inspection.id,
                )
                .order_by(QuarantineGoatCheck.animal_id)
            )
        ).scalars()
    )
    findings = list(
        (
            await db.execute(
                select(QuarantineFinding)
                .where(
                    QuarantineFinding.farm_id == farm_id,
                    QuarantineFinding.inspection_id == inspection.id,
                )
                .order_by(QuarantineFinding.id)
            )
        ).scalars()
    )
    return _VoidedCheck(inspection, checks, findings)


async def last_voided_arrival(
    db: AsyncSession, farm_id: int, batch_id: int
) -> QuarantineInspection | None:
    """The batch's newest arrival check, when it was voided and none is live."""
    newest = (
        await db.execute(
            select(QuarantineInspection)
            .where(
                QuarantineInspection.farm_id == farm_id,
                QuarantineInspection.purchase_batch_id == batch_id,
                QuarantineInspection.kind == INSPECTION_ARRIVAL,
            )
            .order_by(
                QuarantineInspection.voided_at.is_(None).desc(), QuarantineInspection.id.desc()
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return newest if newest is not None and newest.voided_at is not None else None


async def _carry_over(
    db: AsyncSession,
    inspection: QuarantineInspection,
    before: _VoidedCheck,
    on_the_form: set[int],
) -> tuple[list[QuarantineGoatCheck], list[QuarantineFinding]]:
    """What the voided check said of a goat that left since and is not on this
    form stays said (IR35): her row, her findings, her weight and age."""
    checks: list[QuarantineGoatCheck] = []
    findings: list[QuarantineFinding] = []
    old = before.inspection
    if old is None:
        return checks, findings
    for row in before.checks:
        if row.animal_id in on_the_form:
            continue
        animal = await db.get(Animal, row.animal_id)
        if animal is None or animal.farm_id != inspection.farm_id:
            continue
        values = {
            name: getattr(row, name)
            for name in (
                "temperature_c",
                "recheck_temperature_c",
                "famacha",
                "bcs",
                "weight_kg",
                "weight_confirmed",
                "age_months",
                "estimated_dob_before",
                "estimated_dob_after",
                "own_age_recorded_before",
                "nursing_count",
                "visibly_late_pregnant",
                "hold_signs",
                "note",
            )
        }
        check = QuarantineGoatCheck(
            farm_id=inspection.farm_id,
            inspection_id=inspection.id,
            animal_id=animal.id,
            **values,
        )
        db.add(check)
        await db.flush()
        checks.append(check)
        if row.estimated_dob_after is not None and animal.date_of_birth is None:
            animal.estimated_dob = row.estimated_dob_after
            animal.own_age_recorded_on = old.inspected_on
        if row.weight_kg is not None and credible_weight_problem(float(row.weight_kg)) is None:
            db.add(
                WeightRecord(
                    farm_id=inspection.farm_id,
                    animal_id=animal.id,
                    date=old.inspected_on,
                    weight_kg=float(row.weight_kg),
                    notes=WEIGHT_ARRIVAL_NOTE,
                    created_by_id=old.recorded_by_id,
                    quarantine_goat_check_id=check.id,
                    weight_confirmed=row.weight_confirmed,
                )
            )
    kept = {check.animal_id for check in checks}
    for earlier in before.findings:
        if earlier.animal_id not in kept:
            continue
        finding = QuarantineFinding(
            farm_id=inspection.farm_id,
            animal_id=earlier.animal_id,
            purchase_batch_id=earlier.purchase_batch_id,
            inspection_id=inspection.id,
            kind=earlier.kind,
            found_on=earlier.found_on,
            note=earlier.note,
            recorded_by_id=earlier.recorded_by_id,
        )
        _copy_clearance(earlier, finding)
        db.add(finding)
        findings.append(finding)
    await db.flush()
    return checks, findings


async def batch_in_the_shed(db: AsyncSession, farm_id: int, batch_id: int) -> bool:
    """A goat of the batch is still in quarantine: its check and its visit can
    still be put right."""
    return (
        await db.execute(
            select(Animal.id)
            .where(
                Animal.farm_id == farm_id,
                Animal.purchase_batch_id == batch_id,
                Animal.status == AnimalStatus.ACTIVE.value,
                Animal.current_bucket == Bucket.QUARANTINE.value,
            )
            .limit(1)
        )
    ).first() is not None


def may_void_inspection(
    inspection: QuarantineInspection, *, farm: Farm, user: User, today_: date
) -> bool:
    """R38 (1): the owner, or the recorder on the same farm day (and only while
    a goat of the batch is in quarantine: ``batch_in_the_shed``)."""
    if farm.owner_id == user.id:
        return True
    return (
        inspection.recorded_by_id == user.id
        and business_date(inspection.recorded_at, farm.timezone) == today_
    )


async def _refuse_an_emptied_batch(db: AsyncSession, inspection: QuarantineInspection) -> None:
    if not await batch_in_the_shed(db, inspection.farm_id, inspection.purchase_batch_id):
        raise ArrivalConflictError(
            "No goat of this batch is in quarantine any more: its record stands"
        )


async def _send_back(
    db: AsyncSession, farm: Farm, batch_id: int, key: str, user: User, note: str
) -> None:
    """The batch's finished duty of ``key`` goes back to the crew."""
    from .tasks import reject_task

    for duty in (
        await db.execute(
            select(Task)
            .where(
                Task.farm_id == farm.id,
                Task.purchase_batch_id == batch_id,
                Task.title_key == key,
                Task.status.in_([TaskStatus.DONE.value, TaskStatus.VERIFIED.value]),
            )
            .order_by(Task.id)
            .with_for_update()
        )
    ).scalars():
        if duty.status == TaskStatus.VERIFIED.value:
            duty.status = TaskStatus.DONE.value
            duty.verified_by_id = None
            duty.verified_at = None
        await reject_task(db, duty, user, note)
    await db.flush()


async def void_arrival_inspection(
    db: AsyncSession, farm: Farm, inspection: QuarantineInspection, user: User, reason: str
) -> None:
    """Void the check and its findings (D8): the age it set is restored where it
    still holds the check's value, the weights it wrote are removed and the
    batch's arrival duty goes back to PENDING. The settle step the caller runs
    after takes back what the check alone asked for."""
    if inspection.voided_at is not None:
        raise ArrivalConflictError("This arrival check is already voided")
    await _refuse_an_emptied_batch(db, inspection)
    now = utcnow()
    inspection.voided_at = now
    inspection.voided_by_id = user.id
    inspection.void_reason = reason
    for finding in (
        await db.execute(
            select(QuarantineFinding)
            .where(
                QuarantineFinding.farm_id == farm.id,
                QuarantineFinding.inspection_id == inspection.id,
                QuarantineFinding.voided_at.is_(None),
            )
            .order_by(QuarantineFinding.id)
            .with_for_update()
        )
    ).scalars():
        finding.voided_at = now
        finding.voided_by_id = user.id
        finding.void_reason = reason
    await db.flush()
    checks = list(
        (
            await db.execute(
                select(QuarantineGoatCheck).where(
                    QuarantineGoatCheck.farm_id == farm.id,
                    QuarantineGoatCheck.inspection_id == inspection.id,
                )
            )
        ).scalars()
    )
    for check in checks:
        animal = await db.get(Animal, check.animal_id)
        if animal is None:
            continue
        if (
            check.estimated_dob_after is not None
            and animal.date_of_birth is None
            and animal.estimated_dob == check.estimated_dob_after
        ):
            animal.estimated_dob = check.estimated_dob_before
            animal.own_age_recorded_on = check.own_age_recorded_before
    if checks:
        await db.execute(
            delete(WeightRecord).where(
                WeightRecord.farm_id == farm.id,
                WeightRecord.quarantine_goat_check_id.in_([check.id for check in checks]),
            )
        )
    await db.flush()
    await _send_back(db, farm, inspection.purchase_batch_id, ARRIVAL_KEY, user, ARRIVAL_VOIDED_NOTE)


async def void_vet_visit(
    db: AsyncSession, farm: Farm, inspection: QuarantineInspection, user: User, reason: str
) -> None:
    """D8: a day-30 visit's answer voided: its sexes-apart answer stops
    certifying open scans (test_results.certifying_open_scans reads live visits
    only), and the visit goes back for the right answer (repair 5: the form
    takes the answer alone, on the voided visit's own day)."""
    if inspection.voided_at is not None:
        raise ArrivalConflictError("This record is already voided")
    if inspection.kind != INSPECTION_VET_VISIT:
        raise ArrivalInputError("Only an arrival check or a day-30 visit is voided here")
    await _refuse_an_emptied_batch(db, inspection)
    inspection.voided_at = utcnow()
    inspection.voided_by_id = user.id
    inspection.void_reason = reason
    await db.flush()
    await _send_back(db, farm, inspection.purchase_batch_id, VET_VISIT_KEY, user, VISIT_VOIDED_NOTE)


async def clear_finding(
    db: AsyncSession,
    farm: Farm,
    finding: QuarantineFinding,
    user: User,
    *,
    cleared_on: date,
    clearance_kind: str,
    reference: str,
    vet_name: str,
    business_day: date,
) -> list[int]:
    """R62: the vet clears a finding once, with a reference. A goat's vet
    duty for her findings closes when none of hers is left open; clearing the
    look of a late pregnancy ('she is not late', repair 5) closes the review
    that asked how far on she is."""
    if finding.voided_at is not None:
        raise ArrivalConflictError("This finding was voided")
    if finding.cleared_on is not None:
        raise ArrivalConflictError("This finding is already cleared")
    if cleared_on > business_day:
        raise ArrivalInputError("cleared_on cannot be in the future for this farm")
    if cleared_on < finding.found_on:
        raise ArrivalInputError("A finding cannot be cleared before it was found")
    finding.cleared_on = cleared_on
    finding.cleared_by_id = user.id
    finding.clearance_kind = clearance_kind
    finding.clearance_reference = reference.strip()
    finding.vet_name = vet_name.strip()
    await db.flush()
    if finding.kind == LATE_PREGNANT_FINDING:
        return await _done_by(db, finding, SCAN_REVIEW_KEY, user)
    still_open = (
        await db.execute(
            select(QuarantineFinding.id)
            .where(
                QuarantineFinding.farm_id == farm.id,
                QuarantineFinding.animal_id == finding.animal_id,
                QuarantineFinding.kind.in_(list(FINDINGS_NEEDING_CLEARANCE)),
                QuarantineFinding.cleared_on.is_(None),
                QuarantineFinding.voided_at.is_(None),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return [] if still_open is not None else await _done_by(db, finding, FINDING_VET_KEY, user)


async def _done_by(db: AsyncSession, finding: QuarantineFinding, key: str, user: User) -> list[int]:
    """The vet's own duty this clearance answers is done, by whoever typed it."""
    from .quarantine_wants import ARRIVAL_LATE_PREGNANT

    closed: list[int] = []
    for task in (
        await db.execute(
            select(Task)
            .where(
                Task.farm_id == finding.farm_id,
                Task.animal_id == finding.animal_id,
                Task.title_key == key,
                Task.status == TaskStatus.PENDING.value,
            )
            .order_by(Task.id)
            .with_for_update()
        )
    ).scalars():
        problem = (task.title_args or {}).get("problem")
        if key == SCAN_REVIEW_KEY and problem != ARRIVAL_LATE_PREGNANT:
            continue
        task.status = TaskStatus.DONE.value
        task.completed_by_id = user.id
        task.completed_at = utcnow()
        _clear_task_rejection(task)
        closed.append(task.id)
    await db.flush()
    return closed


__all__ = [
    "ARRIVAL_KEY",
    "ARRIVAL_VOIDED_NOTE",
    "FEVER_VET_KEY",
    "FINDING_VET_KEY",
    "WEIGHT_ARRIVAL_NOTE",
    "ArrivalConflictError",
    "ArrivalInputError",
    "ArrivalListChangedError",
    "ArrivalOutcome",
    "GoatArrivalInput",
    "WeightConfirmRequiredError",
    "WeightNotCredibleError",
    "batch_in_the_shed",
    "clear_finding",
    "counted_fever",
    "last_voided_arrival",
    "live_arrival",
    "may_void_inspection",
    "record_arrival_inspection",
    "void_arrival_inspection",
    "void_vet_visit",
]
