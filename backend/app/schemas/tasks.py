"""Pydantic schemas for the tasks/duties module."""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from ..models import MAX_RECUR_DAYS, MAX_TASK_TITLE_LENGTH  # single source of truth
from .common import BoundedId, PostgresText, StrictInputModel, StrictInt

TaskStatusStr = Literal["PENDING", "DONE", "SKIPPED", "VERIFIED"]
TaskCategoryStr = Literal[
    "VACCINE",
    "DEWORMING",
    "ULTRASOUND",
    "KIDDING_DUE",
    "WEANING",
    "BUCKET_MOVE",
    "QUARANTINE",
    "FEED",
    "CLEANING",
    "OTHER",
    "KIDDING_WATCH",
    "BIRTHING_KIT",
    "HEALTH_CHECK",
    "HEAT_WATCH",
    "HOOF_TRIMMING",
    "SPRAYING",
    "DISINFECTION",
    "WEIGHING",
    "REBREED",
    "BUCK_ROTATION",
    "INSURANCE",
    "WATER",
    "FAMACHA",
    "FEED_REORDER",
]

# Manual duties are intentionally operational checklists. Workflow categories
# are created only by their authoritative domain services; accepting them here
# would let a tasks-only role manufacture a row whose completion can move an
# animal or masquerade as a clinical/reproductive protocol step.
ManualTaskCategoryStr = Literal["FEED", "CLEANING", "OTHER"]


class TaskCreateIn(StrictInputModel):
    title: PostgresText = Field(min_length=1, max_length=MAX_TASK_TITLE_LENGTH)
    due_date: date
    category: ManualTaskCategoryStr = "OTHER"
    animal_id: BoundedId | None = None
    assigned_role_id: BoundedId | None = None
    assigned_user_id: BoundedId | None = None
    recur_days: StrictInt | None = Field(default=None, ge=1, le=MAX_RECUR_DAYS)

    @field_validator("due_date")
    @classmethod
    def _sane_year_band(cls, value: date) -> date:
        # A year-1 due date is permanently "overdue" and poisons every
        # dashboard aggregate that counts it; year 2000 mirrors the
        # purchase-date floor (any real duty predating the app is fiction).
        if not 2000 <= value.year <= 2100:
            raise ValueError("due_date must be between year 2000 and 2100")
        return value

    @model_validator(mode="after")
    def recurrence_must_have_representable_successor(self) -> "TaskCreateIn":
        if self.recur_days is not None and self.due_date > date.max - timedelta(
            days=self.recur_days
        ):
            raise ValueError("Recurring due date is too late to schedule its next occurrence")
        return self


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    # Localization contract for generated duties: render the key+args in the
    # worker's language; ``title`` remains the English fallback.
    title_key: str | None
    title_args: dict[str, Any]
    due_date: date
    status: TaskStatusStr
    category: TaskCategoryStr
    auto_generated: bool
    animal_id: int | None
    purchase_batch_id: int | None
    breeding_record_id: int | None
    assigned_role_id: int | None
    assigned_user_id: int | None
    recur_days: int | None
    recurring_series_id: str | None
    completed_by_id: int | None
    completed_at: datetime | None
    verified_by_id: int | None
    verified_at: datetime | None
    verification_note: str | None
    skipped_by_id: int | None
    skipped_at: datetime | None
    skip_reason: str | None
    rejected_by_id: int | None
    rejected_at: datetime | None
    created_at: datetime
    created_by_id: int | None
    # enriched for display
    assigned_role_name: str | None = None
    assigned_user_name: str | None = None
    animal_tag: str | None = None
    needs_verification: bool = False
    action_url: str | None = None  # frontend path of the linked form, if any
    # duties-05: the duty closes only through its record form (a vaccination,
    # deworming, pregnancy scan or kidding), so POST /api/tasks/{id}/complete
    # refuses a bare Done; api._shared.task_requires_form decides both. True
    # also for a generated form duty that lost its link (action_url null).
    requires_form: bool = False
    # medicine-register (register CAL-BAKRID B: every injection or drench is
    # recorded with its product so the server fills the do-not-sell date):
    # a PENDING duty whose work may treat a goat without its own record form
    # (the FAMACHA rounds, the external-parasite checks, the litter checks,
    # the quarantine liver-tonic and AD3E day) links the record form with its
    # type preset ("Record a treatment"). The duty still closes with Done;
    # api._shared.task_treatment_record_url decides it.
    treatment_record_url: str | None = None


class TaskRejectIn(StrictInputModel):
    """Rejection returns a duty to its worker — the note is the only
    explanation they ever see, so it is required (non-blank, <= 255 chars)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    note: PostgresText = Field(min_length=1, max_length=255)


class TaskCompleteIn(StrictInputModel):
    """Degenerate body for the bodyless transitions (completion and, since
    2026-09-28 audit A1, verification): the idempotency claim's request
    fingerprint, where the identity is (actor, farm, task, key). A completion
    without ``performed_at`` (no body, ``{}`` or a null time) keeps this
    fingerprint (duties-02), so a tablet's outbox replay saved before
    TaskCompletionIn existed still matches its committed result."""

    pass


def _in_utc(value: datetime) -> datetime:
    """A device time as a UTC instant. A time whose UTC equivalent falls
    outside the calendar (year 1 east of UTC, year 9999 west of it) is no
    clock reading: refused (422), never a 500 at the conversion."""
    try:
        return value.astimezone(UTC)
    except OverflowError:
        raise ValueError("performed_at is outside the representable range") from None


# duties-02: a time the device recorded, with its timezone offset (a naive
# time is refused), held in UTC so the idempotency fingerprint of one instant
# never depends on the offset it was written with.
DeviceInstant = Annotated[AwareDatetime, AfterValidator(_in_utc)]


# The server's bounds on a device's time (services/tasks.py
# resolve_work_time), for the contract's readers.
_PERFORMED_AT_BOUNDS = (
    "as the device recorded it (the worker tablet's tap or offline draft), with a "
    "timezone offset. Used only within the last 7 days and at most 5 minutes ahead of "
    "the server's clock (capped at its now), never before a scheduled duty's due date "
    "(farm day) nor before the duty was created or sent back; otherwise, and when "
    "absent, the action is dated when the request arrives."
)


class TaskCompletionIn(StrictInputModel):
    """Optional body of POST /api/tasks/{id}/complete (duties-02)."""

    # The worker tablet's saved Done may reach the server hours or days after
    # the work. The accepted time is completed_at; its farm day dates the
    # animal moves, the re-breed prompt and the next occurrence.
    performed_at: DeviceInstant | None = Field(
        default=None, description=f"When the work was done, {_PERFORMED_AT_BOUNDS}"
    )


class TaskSkipIn(StrictInputModel):
    """A skip is an auditable exception to scheduled work; the reason is the
    audit trail, so it is required (non-blank, <= 255 chars)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    reason: PostgresText = Field(min_length=1, max_length=255)
    # When the duty was skipped on the device (duties-02); bounded and used
    # exactly as TaskCompletionIn.performed_at: the accepted time is
    # skipped_at and its farm day dates a repeating duty's next occurrence.
    performed_at: DeviceInstant | None = Field(
        default=None, description=f"When the duty was skipped, {_PERFORMED_AT_BOUNDS}"
    )


class TaskSkipReasonIn(BaseModel):
    """The idempotency fingerprint of a skip without ``performed_at``: the
    reason alone, byte-identical to the request body TaskSkipIn held before
    duties-02, so an outbox replay saved by an older tablet build still
    matches its committed result. Never a route's body."""

    reason: str


class TaskTabsOut(BaseModel):
    today: list[TaskOut]
    overdue: list[TaskOut]
    upcoming: list[TaskOut]
    awaiting: list[TaskOut]  # DONE, needing verification (tasks.verify holders)
    completed: list[TaskOut]  # VERIFIED/DONE/SKIPPED history
    today_total: int
    today_offset: int
    overdue_total: int
    overdue_offset: int
    upcoming_total: int
    upcoming_offset: int
    awaiting_total: int
    awaiting_offset: int
    active_limit: int
    completed_total: int
    completed_limit: int
    completed_offset: int


class TaskAssigneeRoleOut(BaseModel):
    """A live role a duty can be given to (duties-03)."""

    id: int
    name: str
    # Preset key (MANAGER, CLEANER, ...); null for a custom role.
    code: str | None
    # The role holds tasks.view and tasks.complete: its members see the duty
    # and can close it. POST /api/tasks refuses a role (or a worker in a role)
    # that cannot.
    can_complete: bool


class TaskAssigneeMemberOut(BaseModel):
    """An active worker in a live role. Named, never by email or phone."""

    user_id: int
    # api._shared.assignee_label: the worker's name, or "Worker #<id>".
    label: str
    role_id: int
    role_name: str


class TaskAssigneesOut(BaseModel):
    """The New-duty dialog's directory, for every tasks.create holder."""

    roles: list[TaskAssigneeRoleOut]
    members: list[TaskAssigneeMemberOut]
    # Manual category -> the live role a generated duty of that category
    # routes to (TASK_CATEGORY_ROLE_MAP: FEED -> Feeder, CLEANING -> Cleaner),
    # when that role can complete duties. The dialog preselects it; OTHER has
    # no routed role.
    category_roles: dict[str, int]
