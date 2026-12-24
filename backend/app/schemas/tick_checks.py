"""Pydantic schemas for tick checks (medicine-fu-01, pa-27 part 2, OD-7).

A pen's or batch's acaricide treatment answers the tick question
(HealthEventIn.tick_check, asked by POST /api/health/events/medicine-check's
``tick_check``); a COUNTED or NOT_COUNTED answer leaves a recheck duty whose
page posts the recounts (POST /api/health/tick-checks/{id}/recheck). The farm's
tick drug follows the recorded failures (``tick_drug``).
"""

import datetime as dt
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..models.medicine_reference import TICK_CHECK_GOATS, TICK_COUNT_MAX
from .common import BoundedId, PostgresText, StrictBool, StrictInputModel, StrictInt

TickAnswerStr = Literal["COUNTED", "NOT_COUNTED", "NO_TICKS", "TEST_DIP"]
TickResultStr = Literal["WORKED", "FAILED", "UNCLEAR"]
TickUnclearReasonStr = Literal[
    "RETREATED", "GOAT_NOT_COUNTED", "NONE_LEFT", "NO_BEFORE_COUNT", "FEW_TICKS", "APPLICATION"
]
TickDrugStr = Literal["PYRETHROID", "AMITRAZ", "VET"]
TickAskReasonStr = Literal["ASK", "LATE", "SAME_TREATMENT", "SPOT_ONLY_PEN"]
TickWindowStr = Literal["NONE", "NOT_YET", "OPEN", "CLOSED"]
TicksBefore = Annotated[StrictInt, Field(ge=1, le=TICK_COUNT_MAX)]
TicksAfter = Annotated[StrictInt, Field(ge=0, le=TICK_COUNT_MAX)]


class TickCountIn(StrictInputModel):
    """One goat counted before the treatment: its live adult ticks."""

    animal_id: BoundedId
    ticks: TicksBefore


class TickCheckIn(StrictInputModel):
    """The tick question's answer on a pen's or batch's acaricide treatment
    (HealthEventIn.tick_check). COUNTED names exactly the asked number of the
    record's eligible goats (the check's ``count_goats``) with their counts;
    every other answer names none."""

    answer: TickAnswerStr
    marked: list[TickCountIn] = Field(default_factory=list, max_length=TICK_CHECK_GOATS)

    @model_validator(mode="after")
    def _goats(self) -> "TickCheckIn":
        ids = [item.animal_id for item in self.marked]
        if len(set(ids)) != len(ids):
            raise ValueError("tick_check names a goat twice")
        if self.answer != "COUNTED" and self.marked:
            raise ValueError("Only a COUNTED tick check names counted goats")
        return self


class TickIneligibleOut(BaseModel):
    """A goat of the record that cannot be counted: LATE_PREGNANT (late
    pregnancy or kidding: spot-treated only) or RECENTLY_TREATED (another
    acaricide in the 7 days before)."""

    animal_id: int
    why: Literal["LATE_PREGNANT", "RECENTLY_TREATED"]


class TickCheckAskOut(BaseModel):
    """The tick question a pen's or batch's acaricide treatment asks (the
    write applies the same rule). ``asked`` false: LATE (recorded more than 7
    days after the treatment), SAME_TREATMENT (a check of this pen and class
    already stands for this treatment: ``existing_check_id``) or
    SPOT_ONLY_PEN (a late-pregnant or kidding pen: spot-treated only)."""

    asked: bool
    reason: TickAskReasonStr
    existing_check_id: int | None = None
    treated_on: dt.date
    recheck_from: dt.date
    recheck_to: dt.date
    substances: list[str]
    classes: list[str]
    count_goats: int
    max_ticks: int
    min_ticks_before: int
    eligible_animal_ids: list[int] = []
    ineligible: list[TickIneligibleOut] = []


class TickFailureOut(BaseModel):
    """A class the farm recorded as failed: the drug and day of its latest
    live FAILED recheck."""

    cls: str
    substance: str
    on: dt.date
    check_id: int


class TickDrugOut(BaseModel):
    """The farm's tick drug (PYRETHROID, AMITRAZ, or VET: the drug the vet
    names) and the failures that set it."""

    drug: TickDrugStr
    failures: list[TickFailureOut] = []


class TickCheckGoatOut(BaseModel):
    position: int
    animal_id: int
    animal_tag: str
    health_event_id: int
    ticks_before: int | None = None
    ticks_after: int | None = None
    departed: bool = False
    # The animal's status now (ACTIVE, SOLD, DEAD, CULLED).
    status: str


class TickPickableOut(BaseModel):
    """A goat a NOT_COUNTED recheck may pick (given the acaricide, still in
    the herd)."""

    animal_id: int
    animal_tag: str


class TickCheckAuditOut(BaseModel):
    id: int
    action: str
    old_values: dict[str, object]
    reason: str
    actor_id: int | None = None
    acted_at: dt.datetime


class TickCheckOut(BaseModel):
    """One tick check, its marked goats, recheck and correction history.

    ``window``: NONE (no recheck), NOT_YET, OPEN or CLOSED, on the farm's
    business day. ``can_recheck``: the caller may post the recount now (it
    has health.manage, the check awaits its recount, its duty is pending and
    the window is open). ``can_void_recheck``: the owner, or the rechecker on
    the same farm day, may void the recorded result. ``follow_up_task_ids``:
    the re-treat and buy duties a FAILED result created."""

    id: int
    entry_id: int
    bucket: str | None = None
    purchase_batch_id: int | None = None
    treated_on: dt.date
    substances: list[str]
    classes: list[str]
    answer: TickAnswerStr
    recheck_from: dt.date | None = None
    recheck_to: dt.date | None = None
    task_id: int | None = None
    task_status: str | None = None
    result: TickResultStr | None = None
    unclear_reason: TickUnclearReasonStr | None = None
    efficacy_percent: float | None = None
    counted_on: dt.date | None = None
    application_ok: bool | None = None
    rechecked_at: dt.datetime | None = None
    rechecked_by_id: int | None = None
    voided_at: dt.datetime | None = None
    void_reason: str | None = None
    created_at: dt.datetime
    window: TickWindowStr
    can_recheck: bool = False
    can_void_recheck: bool = False
    goats: list[TickCheckGoatOut] = []
    pickable: list[TickPickableOut] = []
    audit: list[TickCheckAuditOut] = []
    follow_up_task_ids: list[int] = []
    tick_drug: TickDrugOut


class TickCheckSummaryOut(BaseModel):
    id: int
    bucket: str | None = None
    purchase_batch_id: int | None = None
    treated_on: dt.date
    substances: list[str]
    classes: list[str]
    answer: TickAnswerStr
    recheck_from: dt.date | None = None
    recheck_to: dt.date | None = None
    result: TickResultStr | None = None
    unclear_reason: TickUnclearReasonStr | None = None
    efficacy_percent: float | None = None
    counted_on: dt.date | None = None
    voided: bool = False
    task_status: str | None = None


class TickCheckListOut(BaseModel):
    checks: list[TickCheckSummaryOut]
    total: int
    limit: int
    offset: int


class TickRecountIn(StrictInputModel):
    """One goat's live adult ticks at the recheck; None: not counted (a goat
    that left the herd needs none, and a goat not found is left empty)."""

    animal_id: BoundedId
    ticks: TicksAfter | None = None


class TickRecheckIn(StrictInputModel):
    """POST /api/health/tick-checks/{id}/recheck. ``counted_on`` defaults to
    the farm's business day and must lie in the recheck window and not after
    that day (else 422 TICK_RECHECK_WINDOW).
    ``failure_confirmed`` answers 409 TICK_FAILURE_CONFIRM, with
    ``application_ok``: whether the pen was treated by the label (fresh
    mix, the label's dilution, every goat wet to the skin)."""

    counted_on: dt.date | None = None
    goats: list[TickRecountIn] = Field(min_length=1, max_length=TICK_CHECK_GOATS)
    failure_confirmed: StrictBool = False
    application_ok: StrictBool | None = None

    @model_validator(mode="after")
    def _shape(self) -> "TickRecheckIn":
        ids = [item.animal_id for item in self.goats]
        if len(set(ids)) != len(ids):
            raise ValueError("goats names a goat twice")
        if self.failure_confirmed and self.application_ok is None:
            raise ValueError("A confirmed failure says whether the pen was treated by the label")
        return self


class TickRecheckVoidIn(StrictInputModel):
    """POST /api/health/tick-checks/{id}/recheck/void: void a wrong recheck
    result (the owner, or the rechecker the same farm day), with the reason
    kept in the audit, and optionally the right counts at once."""

    model_config = ConfigDict(str_strip_whitespace=True)

    reason: PostgresText = Field(min_length=1, max_length=255)
    replacement: TickRecheckIn | None = None
