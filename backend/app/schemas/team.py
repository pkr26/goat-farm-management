"""Pydantic schemas for the team module (workers, roles, permissions)."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from .auth import MAX_EMAIL_LENGTH, WORKER_PIN_MAX_LENGTH, EmailMixin, PasswordString
from .common import BoundedId, PostgresText, StrictBool, StrictInputModel, StrictInt


class WorkerCreateIn(EmailMixin):
    email: str = Field(max_length=MAX_EMAIL_LENGTH)
    # Exactly one credential per worker (enforced by the handler): an
    # owner-provisioned password (force-rotated via the must-change fence)
    # or the tablet PIN below — never both, never neither.
    password: PasswordString | None = Field(default=None, max_length=128)
    name: PostgresText | None = Field(default=None, max_length=120)
    role_id: BoundedId
    # Optional worker-tablet quick sign-in PIN. Digits only — the tablet renders a numeric pad. The
    # deployment's min length (4 dev / 12 production) is enforced by the handler so the wire schema
    # stays environment-independent.
    pin: str | None = Field(
        default=None, min_length=4, max_length=WORKER_PIN_MAX_LENGTH, pattern=r"^[0-9]+$"
    )


class WorkerPinResetIn(StrictInputModel):
    """Owner-managed rotation of one membership's tablet PIN."""

    pin: str = Field(min_length=4, max_length=WORKER_PIN_MAX_LENGTH, pattern=r"^[0-9]+$")


class RoleChangeIn(StrictInputModel):
    role_id: BoundedId


class WorkerStatusIn(StrictInputModel):
    # StrictBool, like every other mutating boolean input: lax coercion would
    # let `1`/`"false"`/`"off"` silently flip a worker's access instead of
    # returning the 422 the strict-input contract promises.
    is_active: StrictBool


class PasswordResetIn(StrictInputModel):
    password: PasswordString = Field(min_length=1, max_length=128)


class MembershipOut(BaseModel):
    id: int
    user_id: int
    email: str
    name: str | None
    role_id: int | None
    role_name: str | None
    is_active: bool
    can_reset_password: bool
    reset_password_block_reason: str | None
    # True when this membership can sign in on the worker tablet by PIN.
    pin_set: bool = False


class NotificationPrefsIn(StrictInputModel):
    """Owner-managed notification preferences for one membership.

    ``verified`` records the owner's assertion that the number was confirmed
    with the worker (there is deliberately no SMS round-trip: notifications
    are never an account-recovery channel).
    """

    phone: str = Field(min_length=10, max_length=20, pattern=r"^\+?[0-9]{10,19}$")
    # StrictBool, like every other mutating boolean: a lax bool here would let 1/"true"/"off" flip
    # an alert opt-in where the sibling worker-status endpoint answers 422 for the same payload.
    daily_digest: StrictBool = False
    screening_flags: StrictBool = False
    kidding_watch: StrictBool = False
    overdue_critical: StrictBool = False
    feed_reorder: StrictBool = False
    movement_restriction: StrictBool = False
    verified: StrictBool = False


class NotificationPrefsOut(BaseModel):
    membership_id: int
    phone: str
    daily_digest: bool
    screening_flags: bool
    kidding_watch: bool
    overdue_critical: bool
    feed_reorder: bool
    movement_restriction: bool
    verified: bool


class RoleIn(StrictInputModel):
    name: PostgresText = Field(min_length=1, max_length=80)
    description: PostgresText | None = Field(default=None, max_length=255)
    permissions: list[str] = Field(default_factory=list, max_length=100)


class RoleUpdateIn(RoleIn):
    """Full replacement guarded against stale role-editor submissions."""

    # Compatibility bridge: all rows introduced by the migration start at 1,
    # so an older SPA can make one safe update. Its next stale/no-token save
    # then conflicts after the server increments the row to 2.
    expected_revision: StrictInt = Field(default=1, ge=1)


class RoleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str | None  # preset key (MOVER/VET/...); None for custom roles
    name: str
    description: str | None
    permissions: list[str]
    revision: int
    member_count: int = 0


class PermissionGroupOut(BaseModel):
    group: str
    codes: list[str]


# What a role-change notice asks (models.core.ROLE_CHANGE_NOTICE_KINDS).
RoleChangeNoticeKind = Literal["manager_plan_and_money"]


class RoleChangeNoticeOut(BaseModel):
    """A permission change a data migration made to one of the farm's roles.

    Shown to the farm owner on the Team page (for example "Farm Manager no
    longer sees Plan or Money", ui-bug-01) until the owner answers it: Keep
    as is (``POST /api/team/role-changes/{notice_id}/dismiss``), Give back
    (``PUT /api/team/roles/{role_id}`` re-adding ``missing_permissions``), or
    the owner's own save of the role. The state lives in role_preset_changes.
    """

    notice_id: int
    role_id: int
    kind: RoleChangeNoticeKind
    # What the migration removed.
    removed_permissions: list[str]
    # What the role still lacks of it (catalog order); never empty.
    missing_permissions: list[str]
    # The description to save with a Give back, so the role card stays true
    # once the permissions are back (the role's own text when the owner
    # wrote one; null when it has none).
    give_back_description: str | None


class TeamOut(BaseModel):
    memberships: list[MembershipOut]
    roles: list[RoleOut]
    permission_groups: list[PermissionGroupOut]
    permission_labels: dict[str, str]
    # Owner only; always [] for anyone else.
    role_changes: list[RoleChangeNoticeOut] = Field(default_factory=list)


def _tablet_label(value: str) -> str:
    """A label is shown on the Team page: trimmed, never blank."""
    trimmed = value.strip()
    if not trimmed:
        raise ValueError("label must not be blank")
    return trimmed


TabletLabel = Annotated[PostgresText, AfterValidator(_tablet_label)]


class TabletDeviceCreateIn(StrictInputModel):
    """Enrol this browser as one of the farm's shared tablets (security-02)."""

    # Optional name the Team page shows ("Shed tablet"); 1-60 characters.
    label: TabletLabel | None = Field(default=None, max_length=60)


class TabletDeviceOut(BaseModel):
    """One enrolled shared tablet. The device token itself is never returned:
    the tablet holds it in an httpOnly cookie and the server keeps its hash."""

    id: int
    farm_id: int
    label: str | None
    created_at: datetime
    # The enrolling owner or manager's name (their email when they have none).
    created_by_name: str | None
    # The last roster use, recorded at most hourly; None until first used.
    last_seen_at: datetime | None
    # True when this request carries this tablet's own device cookie.
    this_device: bool


class TabletDeviceListOut(BaseModel):
    """The farm's live tablets, newest first."""

    items: list[TabletDeviceOut]


class TabletRevokeAllOut(BaseModel):
    revoked: int
