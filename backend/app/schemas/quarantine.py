"""Wire shapes of the quarantine arrival check, findings and batch view
(quarantine-v2 round B): POST /api/quarantine/batches/{id}/arrival-inspection,
POST /api/quarantine/arrival-inspections/{id}/void,
POST /api/quarantine/findings/{id}/clear,
POST /api/quarantine/steps/{task_id}/leave-out and
GET /api/quarantine/batches/{id}."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .common import PastOrTodayDate, PostgresText, StrictInputModel
from .test_results import LabSampleOut

HoldSignStr = Literal[
    "COUGH",
    "FAST_BREATHING",
    "NASAL_DISCHARGE",
    "EYE_DISCHARGE",
    "MOUTH_SORES",
    "DIARRHOEA",
    "POX_LESIONS",
    "FOOT_BLISTERS",
]
FindingKindStr = Literal[
    "ORF",
    "ABSCESS",
    "LAMENESS",
    "FOOT_ROT",
    "ITCHY_CRUSTED",
    "TICKS",
    "LICE",
    "PALE",
    "ORCHITIS",
]
ClearanceKindStr = Literal["VET_NOTE", "LAB_RESULT", "AHD_NOTE"]

MAX_ARRIVAL_GOATS = 600


class GoatArrivalIn(StrictInputModel):
    """One goat's arrival row (R2): temperature after rest (re-taken once cool
    for a hot goat breathing fast), weight, FAMACHA, body score, her own age
    by teeth and size (months), kids at foot, visible late pregnancy, the
    signs that may be a scheduled disease, and what was found."""

    model_config = ConfigDict(str_strip_whitespace=True)

    animal_id: int = Field(ge=1, le=2_147_483_647)
    temperature_c: Decimal = Field(ge=30, le=45, max_digits=3, decimal_places=1)
    recheck_temperature_c: Decimal | None = Field(
        default=None, ge=30, le=45, max_digits=3, decimal_places=1
    )
    weight_kg: Decimal = Field(gt=0, le=1000, max_digits=6, decimal_places=2)
    famacha: int = Field(ge=1, le=5)
    bcs: Decimal = Field(ge=1, le=5, max_digits=2, decimal_places=1)
    age_months: Decimal | None = Field(default=None, gt=0, le=240, max_digits=4, decimal_places=1)
    nursing_count: int | None = Field(default=None, ge=0, le=5)
    visibly_late_pregnant: bool = False
    # Repair 1 (IR11): re-weighed and confirmed, for a weight 3 times or a
    # third of her reference (422 WEIGHT_CONFIRM_REQUIRED otherwise).
    weight_confirmed: bool = False
    hold_signs: list[HoldSignStr] = Field(default_factory=list, max_length=8)
    findings: list[FindingKindStr] = Field(default_factory=list, max_length=9)
    note: PostgresText | None = Field(default=None, max_length=500)


class ArrivalInspectionIn(StrictInputModel):
    """The day-1 arrival check of every goat of the batch in quarantine, with
    the batch's footbath and sexes-apart answers (R2, R3). A goat that was
    there on ``inspected_on`` and left since may be named too, never must be
    (409 QUARANTINE_LIST_CHANGED names who left and who is missing)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    task_id: int | None = Field(default=None, ge=1, le=2_147_483_647)
    inspected_on: PastOrTodayDate | None = None
    footbath_done: bool
    sexes_apart: bool
    goats: list[GoatArrivalIn] = Field(min_length=1, max_length=MAX_ARRIVAL_GOATS)
    note: PostgresText | None = Field(default=None, max_length=500)


class VoidReasonIn(StrictInputModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    reason: PostgresText = Field(min_length=1, max_length=255)


class FindingClearIn(StrictInputModel):
    """R62: the vet clears a finding with a reference (a vet's note, a lab
    result or the AH Department's note) and the vet's name."""

    model_config = ConfigDict(str_strip_whitespace=True)

    cleared_on: PastOrTodayDate | None = None
    clearance_kind: ClearanceKindStr
    reference: PostgresText = Field(min_length=1, max_length=255)
    vet_name: PostgresText = Field(min_length=1, max_length=120)


class LeaveOutIn(StrictInputModel):
    """R58: the goats a treatment step leaves out, with one reason recorded (a
    kid under the drug label's minimum age, the vet's word): ``animal_id``, or
    several ``animal_ids``. ``again_on`` (repair 5: not fit today, too young
    yet): they alone are asked again on that later day; for goats already left out
    of it, from that day, today included, the leave-out is taken back (repair 7)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    animal_id: int | None = Field(default=None, ge=1, le=2_147_483_647)
    animal_ids: list[Annotated[int, Field(ge=1, le=2_147_483_647)]] = Field(
        default_factory=list, max_length=MAX_ARRIVAL_GOATS
    )
    reason: PostgresText = Field(min_length=1, max_length=255)
    again_on: date | None = None

    @model_validator(mode="after")
    def _names_a_goat(self) -> LeaveOutIn:
        if self.animal_id is None and not self.animal_ids:
            raise ValueError("Name the goat, or the goats, to leave out")
        return self

    @property
    def goats(self) -> list[int]:
        return sorted({*self.animal_ids, *([self.animal_id] if self.animal_id else [])})


class GoatCheckOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    animal_id: int
    temperature_c: Decimal | None = None
    recheck_temperature_c: Decimal | None = None
    famacha: int | None = None
    bcs: Decimal | None = None
    weight_kg: Decimal | None = None
    weight_confirmed: bool = False
    age_months: Decimal | None = None
    estimated_dob_before: date | None = None
    estimated_dob_after: date | None = None
    nursing_count: int | None = None
    visibly_late_pregnant: bool = False
    hold_signs: list[str] = Field(default_factory=list)
    note: str | None = None


class InspectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    purchase_batch_id: int
    task_id: int | None = None
    kind: str
    inspected_on: date
    footbath_done: bool | None = None
    sexes_apart: bool
    note: str | None = None
    recorded_at: datetime
    voided_at: datetime | None = None
    void_reason: str | None = None
    checks: list[GoatCheckOut] = Field(default_factory=list)
    can_void: bool = False


class FindingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    animal_id: int
    animal_tag: str | None = None
    purchase_batch_id: int | None = None
    inspection_id: int | None = None
    kind: str
    found_on: date
    note: str | None = None
    needs_clearance: bool = False
    cleared_on: date | None = None
    clearance_kind: str | None = None
    clearance_reference: str | None = None
    vet_name: str | None = None
    voided_at: datetime | None = None


class ArrivalInspectionOut(BaseModel):
    inspection: InspectionOut
    findings: list[FindingOut] = Field(default_factory=list)
    created_task_ids: list[int] = Field(default_factory=list)


class ArrivalVoidOut(BaseModel):
    inspection: InspectionOut
    skipped_task_ids: list[int] = Field(default_factory=list)


class FindingClearOut(BaseModel):
    finding: FindingOut
    closed_task_ids: list[int] = Field(default_factory=list)


class BarOut(BaseModel):
    reason: str
    slaughter_only: bool
    placed_on: date


class InvestigationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    status: str
    started_on: date
    closed_on: date | None = None
    # Repair 1 (IR18): an RBPT reactor's case (a confirmation pair closes
    # it), whatever its first trigger's kind (services/brucellosis_case).
    reactor: bool = False


class QuarantineGoatOut(BaseModel):
    """One goat of the batch: where she is, whether her age is her own
    (R28), her checks, findings, samples, bars and brucellosis investigation."""

    animal_id: int
    tag: str
    sex: str
    status: str
    current_bucket: str
    age_known: bool
    estimated_dob: date | None = None
    in_brucellosis_cohort: bool = False
    findings: list[FindingOut] = Field(default_factory=list)
    samples: list[LabSampleOut] = Field(default_factory=list)
    bars: list[BarOut] = Field(default_factory=list)
    investigation: InvestigationOut | None = None
    # Repair 5. The day she left the shed (null: still there); a Johne's suspect
    # (OD-19 part 3: her positive blood test did not repeat; both tests again 6
    # months after her release); her open pregnancy from an estimate, which the
    # vet can correct (``POST /api/breeding/{id}/correct-estimate``).
    left_on: date | None = None
    johnes_suspect: bool = False
    estimated_pregnancy_id: int | None = None
    gestation_day: int | None = None


class QuarantineStepOut(BaseModel):
    id: int
    title_key: str | None = None
    title: str
    category: str
    status: str
    due_date: date
    title_args: dict[str, object] = Field(default_factory=dict)
    animal_ids: list[int] = Field(default_factory=list)
    action_url: str | None = None
    # Repair 5: a treatment step's own record form.
    treatment_record_url: str | None = None


class StandingLeaveOutOut(BaseModel):
    """A goat in the shed somebody left out of a treatment, and that word stands
    (repair 7). ``task_id``: the duty it was said on, open or closed by it, where
    ``POST /api/quarantine/steps/{task_id}/leave-out`` with ``again_on`` takes it
    back; ``asked_on``: the day an open duty asks about her again anyway."""

    animal_id: int
    tag: str
    task_id: int
    title_key: str
    reason: str
    on: date
    asked_on: date | None = None


class QuarantineBatchOut(BaseModel):
    """GET /api/quarantine/batches/{id} (round B: the goats, the live
    inspections, findings, samples, bars, investigations and the batch's
    pending steps; round C adds each goat's release blocks, the hold and the
    cohort)."""

    batch_id: int
    purchase_date: date
    sex: str | None = None
    purpose: str
    goats: list[QuarantineGoatOut] = Field(default_factory=list)
    inspections: list[InspectionOut] = Field(default_factory=list)
    pooled_samples: list[LabSampleOut] = Field(default_factory=list)
    steps: list[QuarantineStepOut] = Field(default_factory=list)
    # Repair 7: the goats left out of a treatment for good.
    left_out: list[StandingLeaveOutOut] = Field(default_factory=list)
    # Repair 5: the last arrival check, when it was voided and no corrected one
    # is recorded yet: its values and findings fill the form.
    voided_arrival: InspectionOut | None = None
    voided_findings: list[FindingOut] = Field(default_factory=list)


__all__ = [
    "ArrivalInspectionIn",
    "ArrivalInspectionOut",
    "ArrivalVoidOut",
    "BarOut",
    "FindingClearIn",
    "FindingClearOut",
    "FindingOut",
    "GoatArrivalIn",
    "GoatCheckOut",
    "InspectionOut",
    "InvestigationOut",
    "LeaveOutIn",
    "QuarantineBatchOut",
    "QuarantineGoatOut",
    "QuarantineStepOut",
    "StandingLeaveOutOut",
    "VoidReasonIn",
]
