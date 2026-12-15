"""Team management (requires team.manage — the owner by default): workers,
their roles, password resets, and the farm's custom/preset roles."""

import asyncio
import hashlib
import json
import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, literal, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from .. import metrics
from ..audit import security_event
from ..core.config import get_settings
from ..deps import (
    CurrentFarm,
    CurrentUser,
    DbSession,
    require_live_session_family,
    require_perm,
    revoke_membership_pin_sessions,
    revoke_user_sessions,
)
from ..models import (
    Farm,
    FarmMembership,
    NotificationRecipient,
    Role,
    TabletDevice,
    Task,
    User,
)
from ..permissions import (
    ALL_PERMISSIONS,
    PERMISSION_DEPENDENCIES,
    PERMISSION_GROUPS,
    PERMISSIONS,
    ROLE_PRESET_CODES,
    normalise_manager_description,
)
from ..ratelimit import auth_limiter
from ..schemas.auth import WORKER_PIN_MAX_LENGTH
from ..schemas.common import (
    COMMON_ERROR_RESPONSES,
    MAX_INT32_ID,
    PIN_LENGTH_REASON,
    ReasonedHTTPException,
    lifecycle_conflict,
    stale_state_conflict,
    standing_quota,
)
from ..schemas.team import (
    MembershipOut,
    NotificationPrefsIn,
    NotificationPrefsOut,
    PasswordResetIn,
    PermissionGroupOut,
    RoleChangeIn,
    RoleChangeNoticeOut,
    RoleIn,
    RoleOut,
    RoleUpdateIn,
    TabletDeviceCreateIn,
    TabletDeviceListOut,
    TabletDeviceOut,
    TabletRevokeAllOut,
    TeamOut,
    WorkerCreateIn,
    WorkerPinResetIn,
    WorkerStatusIn,
)
from ..security import (
    PASSWORD_SESSION_SCOPE,
    PasswordWorkCapacityError,
    SessionScope,
    hash_password_async,
    password_policy_error,
)
from ..services import IdempotencyKey, execute_idempotent
from ..services.idempotency import replay_idempotent_if_committed
from ..services.role_change_notices import (
    KeepOutcome,
    keep,
    open_notices,
    settle_after_owner_role_update,
)
from ..services.tablets import (
    live_tablet_clause,
    mint_tablet_token,
    presented_tablet_token,
    set_tablet_cookie,
    tablet_token_digest,
)
from ..utils import utcnow

router = APIRouter(prefix="/api/team", tags=["team"], responses=COMMON_ERROR_RESPONSES)
logger = logging.getLogger("goatfarm.team")


def _audit_event(
    db: AsyncSession,
    event: str,
    *,
    farm_id: int,
    actor_id: int,
    summary: str,
    targets: dict[str, int | str | bool | None],
) -> None:
    """Queue the event inside the mutation transaction; log it as projection."""
    security_event(
        event,
        summary,
        session=db,
        farm_id=farm_id,
        actor_id=actor_id,
        **targets,
    )


TEAM_PERM = Annotated[set[str], Depends(require_perm("team.manage"))]

# Generic refusal for any pre-existing account in create_worker. Until an
# email-verified invitation/acceptance flow exists, a farm must never silently
# attach somebody else's global identity to its roster.
CANT_ADD_TO_TEAM = "That email can't be added to this farm's team."
RESET_PASSWORD_INACTIVE_REASON = "Reactivate this membership before resetting the password."
RESET_PASSWORD_SELF_SERVICE_REASON = "This account must use self-service password recovery."
RESET_PASSWORD_OWNER_ONLY_REASON = "Only the farm owner can reset worker passwords."
# security-01: the memberships no tablet PIN may be set on. A PIN rotation used
# to reach every session of the global account, including a former worker's own
# farm; worker_login always refuses the farm owner, so an owner PIN was useless.
PIN_RESET_INACTIVE_REASON = "Reactivate this membership before setting a tablet PIN."
PIN_RESET_OWNER_REASON = "Farm owners cannot sign in with a tablet PIN."
PIN_RESET_OPERATION = "team.workers.reset-pin"
ROLE_SCOPE_REASON = "You can only manage workers and roles within your own permissions."
TEAM_CAPACITY_REASON = "This farm has reached its team-member limit."
ROLE_CAPACITY_REASON = "This farm has reached its role limit."
CREATE_WORKER_OWNER_ONLY_REASON = "Only the farm owner can create worker accounts."
TEAM_RESPONSE_OVERFLOW_REASON = (
    "This farm exceeds the configured team response limit; "
    "archive legacy memberships before retrying."
)
ROLE_RESPONSE_OVERFLOW_REASON = (
    "This farm exceeds the configured role response limit; archive legacy roles before retrying."
)
TEAM_PASSWORD_WORK_LIMIT_REASON = "Too many worker password operations — please try again later."
TEAM_PASSWORD_WORK_SCOPE = "team-password-work"
TEAM_PASSWORD_RESERVATION_SCOPE = "team-password-work-in-flight"
MAX_WORKER_IDEMPOTENCY_GATES = 10_000
# The owner's role-change notices (ui-bug-01, services.role_change_notices).
ROLE_CHANGE_NOTICE_NOT_FOUND = "Role-change notice not found."
ROLE_CHANGE_NOTICE_SETTLED = "This role-change notice was already answered or no longer applies."
ROLE_CHANGE_OWNER_ONLY_REASON = "Only the farm owner can answer role-change notices."

# Namespace for the per-farm team/role provisioning mutex. Advisory lock keys
# are global to the database, so every acquisition of it must pass this.
TEAM_PROVISIONING_LOCK_NAMESPACE = 4712


@dataclass
class _WorkerIdempotencyGate:
    lock: asyncio.Lock
    users: int = 0


_worker_idempotency_gates: dict[tuple[int, int, str], _WorkerIdempotencyGate] = {}


@asynccontextmanager
async def _serialize_worker_idempotency(
    *,
    farm_id: int,
    actor_id: int,
    key: str | None,
) -> AsyncIterator[None]:
    """Coalesce same-key preparation without retaining a DB connection.

    The deployment runs one API worker because auth throttles are in-memory.
    This small in-process gate therefore prevents simultaneous retries from
    repeating Argon work. PostgreSQL idempotency remains authoritative across
    restarts/processes, so correctness never depends on this optimization.
    """
    if key is None:
        yield
        return
    identity = (farm_id, actor_id, hashlib.sha256(key.encode("ascii")).hexdigest())
    gate = _worker_idempotency_gates.get(identity)
    if gate is None:
        if len(_worker_idempotency_gates) >= MAX_WORKER_IDEMPOTENCY_GATES:
            # Correctness still comes from PostgreSQL; only the local
            # duplicate-work optimization is skipped at the memory ceiling.
            yield
            return
        gate = _WorkerIdempotencyGate(lock=asyncio.Lock())
        _worker_idempotency_gates[identity] = gate
    # No await occurs between lookup and increment; on the single event-loop
    # thread this is an atomic reference acquisition.
    gate.users += 1
    try:
        async with gate.lock:
            yield
    finally:
        gate.users -= 1
        if gate.users == 0 and _worker_idempotency_gates.get(identity) is gate:
            _worker_idempotency_gates.pop(identity, None)


@dataclass(frozen=True)
class PreparedWorkerCreate:
    payload: WorkerCreateIn
    actor_id: int
    actor_token_version: int
    actor_family_id: str
    farm_id: int


@dataclass(frozen=True)
class PreparedPasswordReset:
    payload: PasswordResetIn
    password_hash: str
    actor_id: int
    actor_token_version: int
    actor_family_id: str
    farm_id: int


@dataclass(frozen=True)
class PreparedPinReset:
    """Post-Argon snapshot for the owner PIN rotation (mirrors the password
    reset preparation: everything expensive happens before any lock)."""

    membership_id: int
    pin_hash: str
    # Raw PIN only so execute_idempotent's SENSITIVE-operation HMAC can
    # fingerprint the request; nothing raw is persisted (services.idempotency).
    raw_pin: str
    actor_id: int
    actor_token_version: int
    actor_family_id: str
    farm_id: int


def _team_password_work_throttled(actor_id: int) -> bool:
    settings = get_settings()
    return settings.auth_rate_limit_enabled and auth_limiter.is_blocked(
        TEAM_PASSWORD_WORK_SCOPE,
        str(actor_id),
        settings.auth_rate_limit_max_attempts,
        settings.auth_rate_limit_window_seconds,
    )


def _team_password_rate_error(actor_id: int) -> HTTPException:
    logger.info("team password work throttled (actor_id=%s)", actor_id)
    metrics.record_auth_rate_limit_rejection(TEAM_PASSWORD_WORK_SCOPE)
    return HTTPException(
        status_code=429,
        detail=TEAM_PASSWORD_WORK_LIMIT_REASON,
        headers={"Retry-After": str(get_settings().auth_rate_limit_window_seconds)},
    )


def _validate_worker_pin(pin: str) -> None:
    """Deployment-configured minimum length; digits/shape are schema-level.

    The English detail is unchanged; reason PIN_LENGTH and {min, max} let the
    Team page say the accepted length in the owner's language (ui-bug-09).
    """
    minimum = get_settings().worker_pin_min_length
    if len(pin) < minimum:
        raise ReasonedHTTPException(
            400,
            detail=f"A worker PIN must be at least {minimum} digits on this deployment",
            reason=PIN_LENGTH_REASON,
            params={"min": minimum, "max": WORKER_PIN_MAX_LENGTH},
        )


async def _hash_team_password(password: str, *, actor_id: int) -> str:
    """Admit one bounded Argon workflow per owner and charge it up front.

    The global password pool is deliberately non-queuing. Without this
    actor-level admission, one authenticated owner can occupy every Argon slot
    with worker creates/resets and make unrelated logins fail. Create and reset
    share both the in-flight reservation and sliding-window budget so switching
    endpoints or farms cannot bypass either control.
    """
    key = str(actor_id)
    if _team_password_work_throttled(actor_id):
        raise _team_password_rate_error(actor_id)
    if not auth_limiter.try_reserve(TEAM_PASSWORD_RESERVATION_SCOPE, key):
        metrics.record_auth_rate_limit_rejection(TEAM_PASSWORD_RESERVATION_SCOPE)
        raise PasswordWorkCapacityError("Owner already has password work in flight")
    work: asyncio.Task[str] | None = None
    try:
        # Close the check/reserve race before expensive work. The reservation
        # is synchronous and shared by both team password endpoints.
        if _team_password_work_throttled(actor_id):
            raise _team_password_rate_error(actor_id)
        settings = get_settings()
        if settings.auth_rate_limit_enabled:
            auth_limiter.record(
                TEAM_PASSWORD_WORK_SCOPE,
                key,
                settings.auth_rate_limit_window_seconds,
                max_attempts=settings.auth_rate_limit_max_attempts,
            )
        # Keep the owner reservation until native Argon work really finishes.
        # Cancelling/disconnecting an HTTP request must not release this slot
        # while security._run_password_work intentionally continues its shielded
        # thread; otherwise one owner can cancel/retry to occupy every global
        # worker despite the per-owner admission rule.
        work = asyncio.create_task(hash_password_async(password))

        def release_when_finished(finished: asyncio.Task[str]) -> None:
            auth_limiter.release(TEAM_PASSWORD_RESERVATION_SCOPE, key)
            # A disconnected caller no longer awaits the task. Retrieve a late
            # exception to avoid an unhandled-task warning; the HTTP response is
            # already gone, so there is nowhere else to propagate it.
            if not finished.cancelled():
                finished.exception()

        try:
            return await asyncio.shield(work)
        finally:
            if work.done():
                release_when_finished(work)
            else:
                work.add_done_callback(release_when_finished)
    finally:
        # Admission failures occur before ``work`` exists and must release
        # synchronously. Once work starts, its completion callback owns release.
        if work is None:
            auth_limiter.release(TEAM_PASSWORD_RESERVATION_SCOPE, key)


async def _preflight_worker_create(db: AsyncSession, farm: Farm, payload: WorkerCreateIn) -> None:
    """Reject cheap farm-local failures before consuming an Argon slot.

    These observations are rechecked under the Farm/Role locks in the final
    mutation. Global email existence stays after hashing so this preflight
    does not create a timing-based account-enumeration signal.
    """
    settings = get_settings()
    count = (
        await db.execute(
            select(func.count())
            .select_from(FarmMembership)
            .join(User, User.id == FarmMembership.user_id)
            .where(FarmMembership.farm_id == farm.id, User.deleted_at.is_(None))
        )
    ).scalar_one()
    if count >= settings.max_team_members_per_farm:
        raise standing_quota(detail=TEAM_CAPACITY_REASON)
    try:
        await _get_role(db, farm, payload.role_id)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(status_code=400, detail="Pick a valid role.") from None
        raise


async def _prepare_worker_create(
    payload: WorkerCreateIn,
    request: Request,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> PreparedWorkerCreate:
    """Authorize and snapshot the owner before idempotency arbitration.

    Mutable capacity/role checks and password work intentionally happen inside
    the idempotent mutation.  An already-committed retry must be replayed before
    those preconditions are re-evaluated, and simultaneous duplicates must let
    PostgreSQL choose one claimant before either repeats Argon work.
    """
    if user.id != farm.owner_id:
        raise HTTPException(status_code=403, detail=CREATE_WORKER_OWNER_ONLY_REASON)
    actor_id = user.id
    actor_token_version = user.token_version
    actor_family_id = request.state.authenticated_family_id
    farm_id = farm.id
    # CurrentFarm pins the canonical owner authorization bundle on unsafe
    # requests. End that transaction, then let the route reauthorize this exact
    # principal snapshot immediately before idempotency/farm arbitration.
    await db.rollback()
    return PreparedWorkerCreate(
        payload=payload,
        actor_id=actor_id,
        actor_token_version=actor_token_version,
        actor_family_id=actor_family_id,
        farm_id=farm_id,
    )


async def _prepare_password_reset(
    payload: PasswordResetIn,
    request: Request,
    membership_id: int,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> PreparedPasswordReset:
    """Authorize the owner, then hash without holding a DB connection."""
    if user.id != farm.owner_id:
        raise HTTPException(status_code=403, detail=RESET_PASSWORD_OWNER_ONLY_REASON)
    error = password_policy_error(payload.password)
    if error:
        raise HTTPException(status_code=400, detail=error)
    # Resolve bounds, tenant ownership and the advertised reset policy before
    # Argon. Every condition is revalidated under mutation locks after hashing.
    membership = await _get_membership(db, farm, membership_id)
    reset_policy = await _reset_password_policy_for_membership(db, membership)
    if not reset_policy[0]:
        raise HTTPException(status_code=400, detail=reset_policy[1])
    actor_id = user.id
    actor_token_version = user.token_version
    actor_family_id = request.state.authenticated_family_id
    farm_id = farm.id
    await db.rollback()
    return PreparedPasswordReset(
        payload=payload,
        password_hash=await _hash_team_password(payload.password, actor_id=actor_id),
        actor_id=actor_id,
        actor_token_version=actor_token_version,
        actor_family_id=actor_family_id,
        farm_id=farm_id,
    )


async def _prepare_pin_reset(
    payload: WorkerPinResetIn,
    request: Request,
    membership_id: int,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
    idempotency_key: IdempotencyKey = None,
) -> PreparedPinReset:
    """Authorize the owner and hash the PIN without holding a connection."""
    if user.id != farm.owner_id:
        raise HTTPException(status_code=403, detail=RESET_PASSWORD_OWNER_ONLY_REASON)
    _validate_worker_pin(payload.pin)
    # Tenant ownership, an active membership and a non-owner target, before
    # Argon (security-01). Unlike a password reset, the account need not be
    # one this farm provisioned: the PIN is this membership's own credential,
    # and the mutation decides under its locks how far the rotation reaches.
    membership = await _get_membership(db, farm, membership_id)
    refusal = _pin_reset_refusal(membership, farm)
    if refusal is not None and (
        idempotency_key is None
        or await replay_idempotent_if_committed(
            db,
            # Probe only: execute_idempotent replays the result below.
            http_response=Response(),
            key=idempotency_key,
            farm_id=farm.id,
            actor_id=user.id,
            operation=PIN_RESET_OPERATION,
            payload=WorkerPinResetIn(pin=payload.pin),
            path_identity={"membership_id": membership_id},
            response_type=MembershipOut,
        )
        is None
    ):
        # A retry of a reset that committed before the membership changed
        # still replays its result instead of reporting a false failure.
        raise HTTPException(status_code=400, detail=refusal)
    actor_id = user.id
    actor_token_version = user.token_version
    actor_family_id = request.state.authenticated_family_id
    farm_id = farm.id
    await db.rollback()
    return PreparedPinReset(
        membership_id=membership_id,
        pin_hash=await _hash_team_password(payload.pin, actor_id=actor_id),
        raw_pin=payload.pin,
        actor_id=actor_id,
        actor_token_version=actor_token_version,
        actor_family_id=actor_family_id,
        farm_id=farm_id,
    )


PreparedWorkerCreateDep = Annotated[PreparedWorkerCreate, Depends(_prepare_worker_create)]
PreparedPasswordResetDep = Annotated[PreparedPasswordReset, Depends(_prepare_password_reset)]
PreparedPinResetDep = Annotated[PreparedPinReset, Depends(_prepare_pin_reset)]


async def _reauthorize_prepared_owner(
    db: AsyncSession,
    *,
    actor_id: int,
    actor_token_version: int,
    actor_family_id: str,
    farm_id: int,
) -> tuple[User, Farm]:
    """Revalidate the exact owner snapshot after off-transaction preparation."""
    user = (
        await db.execute(
            select(User)
            .where(
                User.id == actor_id,
                User.token_version == actor_token_version,
                User.deleted_at.is_(None),
            )
            .execution_options(populate_existing=True)
            .with_for_update(read=True)
        )
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=401, detail="Session has been revoked")
    await require_live_session_family(db, user.id, actor_family_id, PASSWORD_SESSION_SCOPE)
    farm = (
        await db.execute(select(Farm).where(Farm.id == farm_id, Farm.owner_id == actor_id))
    ).scalar_one_or_none()
    if farm is None:
        # Match CurrentFarm's non-enumerating response if ownership changed or
        # the farm vanished while the password was being hashed.
        raise HTTPException(status_code=404, detail="Farm not found")
    return user, farm


def _reset_password_policy(
    membership: FarmMembership, *, owns_farm: bool, has_other_membership: bool
) -> tuple[bool, str | None]:
    """Return the stable, tenant-safe password-reset capability contract."""
    if not membership.is_active:
        return False, RESET_PASSWORD_INACTIVE_REASON
    if not membership.account_provisioned_by_farm or owns_farm or has_other_membership:
        # Do not reveal whether the global identity owns a farm, belongs to a
        # different team, or predates secure provisioning.
        return False, RESET_PASSWORD_SELF_SERVICE_REASON
    return True, None


def _pin_reset_refusal(membership: FarmMembership, farm: Farm) -> str | None:
    """Why no tablet PIN may be set on this membership, or None (security-01).

    The farm owner never signs in by PIN (worker_login refuses the owner), so
    an owner PIN only adds the owner to the tablet roster. An inactive
    membership is someone who left: reactivating it is the deliberate step
    before they get a tablet credential again, as for a password reset.
    """
    if membership.user_id == farm.owner_id:
        return PIN_RESET_OWNER_REASON
    if not membership.is_active:
        return PIN_RESET_INACTIVE_REASON
    return None


async def _reset_password_policy_for_membership(
    db: AsyncSession, membership: FarmMembership
) -> tuple[bool, str | None]:
    """Resolve global affiliations in one bounded query for mutation responses."""
    if not membership.is_active or not membership.account_provisioned_by_farm:
        return _reset_password_policy(membership, owns_farm=False, has_other_membership=False)
    affiliations = (
        await db.execute(
            select(
                select(Farm.id)
                .where(Farm.owner_id == membership.user_id)
                .exists()
                .label("owns_farm"),
                select(FarmMembership.id)
                .where(
                    FarmMembership.user_id == membership.user_id,
                    FarmMembership.farm_id != membership.farm_id,
                )
                .exists()
                .label("has_other_membership"),
            )
        )
    ).one()
    return _reset_password_policy(
        membership,
        owns_farm=bool(affiliations.owns_farm),
        has_other_membership=bool(affiliations.has_other_membership),
    )


def _membership_out(
    membership: FarmMembership,
    reset_policy: tuple[bool, str | None],
    user: User,
    farm: Farm,
) -> MembershipOut:
    role = membership.role
    if user.id != farm.owner_id:
        # Passwords belong to the global User, not this farm-local membership.
        # A delegated team manager may administer the roster, but only the
        # owner may take over a provisioned account's credentials.
        reset_policy = (False, RESET_PASSWORD_OWNER_ONLY_REASON)
    can_reset_password, reset_password_block_reason = reset_policy
    return MembershipOut(
        id=membership.id,
        user_id=membership.user_id,
        email=membership.user.email,
        name=membership.user.name,
        role_id=membership.role_id,
        role_name=role.name if role else None,
        is_active=membership.is_active,
        can_reset_password=can_reset_password,
        reset_password_block_reason=reset_password_block_reason,
        pin_set=membership.pin_hash is not None,
    )


def _role_out(role: Role, member_count: int) -> RoleOut:
    selected = role.permission_set()
    return RoleOut(
        id=role.id,
        code=role.code,
        name=role.name,
        description=role.description,
        permissions=[
            code for _group, codes in PERMISSION_GROUPS for code in codes if code in selected
        ],
        revision=role.revision,
        member_count=member_count,
    )


async def _get_membership(
    db: AsyncSession,
    farm: Farm,
    membership_id: int,
    *,
    for_update: bool = False,
    no_key_update: bool = False,
) -> FarmMembership:
    # Ids above the int4 PK ceiling cannot exist — 404, never an asyncpg
    # int32 DataError (500).
    if not 1 <= membership_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail="Membership not found")
    statement = (
        select(FarmMembership)
        .options(selectinload(FarmMembership.user), selectinload(FarmMembership.role))
        .where(
            FarmMembership.id == membership_id,
            FarmMembership.farm_id == farm.id,
            FarmMembership.user.has(User.deleted_at.is_(None)),
        )
    )
    if for_update:
        # SQLAlchemy's key_share=True without read=True renders PostgreSQL
        # FOR NO KEY UPDATE. It serializes is_active changes but remains
        # compatible with the KEY SHARE lock acquired by a Task FK insert.
        statement = statement.with_for_update(key_share=no_key_update)
        statement = statement.execution_options(populate_existing=True)
    result = await db.execute(statement)
    membership = result.scalar_one_or_none()
    if membership is None or membership.farm_id != farm.id:
        raise HTTPException(status_code=404, detail="Membership not found")
    return membership


async def _get_role(
    db: AsyncSession,
    farm: Farm,
    role_id: int,
    *,
    for_update: bool = False,
    no_key_update: bool = False,
    for_share: bool = False,
) -> Role:
    statement = select(Role).where(
        Role.id == role_id,
        Role.farm_id == farm.id,
        Role.deleted_at.is_(None),
    )
    if for_update:
        statement = statement.with_for_update(key_share=no_key_update)
        statement = statement.execution_options(populate_existing=True)
    elif for_share:
        statement = statement.with_for_update(read=True)
        statement = statement.execution_options(populate_existing=True)
    role = (
        (await db.execute(statement)).scalar_one_or_none() if 1 <= role_id <= MAX_INT32_ID else None
    )
    if role is None or role.farm_id != farm.id:
        raise HTTPException(status_code=404, detail="Role not found")
    return role


async def _pin_membership_user(
    db: AsyncSession,
    membership: FarmMembership,
) -> User:
    """Lock and revalidate a roster target after the Membership lock.

    Account deletion intentionally does not enumerate an identity's retained
    memberships. Without this second lock, a status/role request can pass the
    membership query while the User is live, then reactivate or rewrite that
    membership after deletion commits. Keeping Membership -> User matches the
    authorization/task/reset lock graph and makes the roster mutation linearize
    wholly before deletion or fail after it.
    """
    target = (
        await db.execute(
            select(User)
            .where(User.id == membership.user_id, User.deleted_at.is_(None))
            .execution_options(populate_existing=True)
            .with_for_update(read=True, of=User)
        )
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="Membership not found")
    membership.user = target
    return target


async def _pin_membership_role(
    db: AsyncSession,
    farm: Farm,
    membership: FarmMembership,
) -> Role:
    """Durably revalidate a target membership's effective role.

    Team lifecycle routes lock Membership first, then Role FOR SHARE. Permission
    edits therefore either win first and are seen by the peer-manager guards,
    or wait until the authorized lifecycle change commits. SHARE is sufficient
    because these routes do not edit Role and avoids role-to-role upgrade
    cycles when two workers exchange roles concurrently.
    """
    role = await _get_role(db, farm, membership.role_id, for_share=True)
    membership.role = role
    return role


def _guard_peer_manager(membership: FarmMembership, user: User, farm: Farm) -> None:
    """A non-owner team.manage holder may not act on a peer whose
    role ALSO grants team.manage — otherwise one manager could demote,
    deactivate, or password-reset another (insider lockout/account hijack
    only the owner can undo). The owner is exempt; targets without
    team.manage stay delegable."""
    if user.id == farm.owner_id:
        return
    role = membership.role
    if role is not None and "team.manage" in role.permission_set():
        raise HTTPException(
            status_code=403, detail="Only the farm owner can manage other team managers."
        )


async def _locked_membership(
    db: AsyncSession,
    farm: Farm,
    user: User,
    membership_id: int,
    *,
    self_service_detail: str | None = None,
    pin_user: bool = True,
) -> FarmMembership:
    """The one lock bundle every worker-lifecycle mutation runs under.

    FOR NO KEY UPDATE membership lock → self-service guard → Membership→User
    pin → Membership→Role pin → peer-manager re-guard. change_role
    and set_worker_status repeat this sequence verbatim (reset_pin too, with the
    farm-owner refusal as its self-service guard); reset_password runs
    the owner-only variant (password-reset eligibility excludes farm owners, and
    ``pin_user=False`` because it takes the stronger FOR UPDATE User row lock
    itself and must keep its own distinct 400 on a vanished account).

    Keeping the sequence in one place keeps the lock graph linear
    (Membership → User → Role) and the re-guard semantics identical across
    routes. The NO KEY UPDATE lock mutates only is_active/role_id, never the
    (farm_id, user_id) key Task rows FK-reference, so it does not block the
    KEY SHARE lock a concurrent task insert (auto-generation, duty spawning)
    acquires on this membership row.
    """
    membership = await _get_membership(
        db,
        farm,
        membership_id,
        for_update=True,
        no_key_update=True,
    )
    if self_service_detail is not None and membership.user_id == user.id:
        raise HTTPException(status_code=400, detail=self_service_detail)
    if pin_user:
        await _pin_membership_user(db, membership)
    # The role re-pin runs for owners too: the owner path skips the
    # peer-manager/scope guards but must still fail closed (404) on a
    # membership whose role was tombstoned instead of reactivating a zombie
    # roster row. Owner authorization holds no Membership lock, so the
    # Membership → User → Role order stays acyclic for them.
    await _pin_membership_role(db, farm, membership)
    _guard_peer_manager(membership, user, farm)
    return membership


def _guard_manager_role(role: Role, user: User, farm: Farm) -> None:
    """Only the owner may assign, edit, or delete a role that can manage team.

    `team.manage` includes global-password resets and roster administration;
    allowing one holder to create another holder is privilege delegation, not
    ordinary worker management.
    """
    if user.id != farm.owner_id and "team.manage" in role.permission_set():
        raise HTTPException(
            status_code=403, detail="Only the farm owner can manage team-manager roles."
        )


def _guard_role_scope(role: Role | None, perms: set[str], user: User, farm: Farm) -> None:
    """Keep delegated roster administration below the caller's RBAC ceiling.

    A non-owner with ``team.manage`` may create or reassign workers only into
    roles whose complete effective permission set they already hold. Otherwise
    they can provision an alternate account with a richer role and log into it.
    The same guard on a target's current role prevents a delegated manager from
    taking control of an already more-privileged account through reassignment.
    """
    if user.id == farm.owner_id or role is None:
        return
    if not role.permission_set().issubset(perms):
        raise HTTPException(status_code=403, detail=ROLE_SCOPE_REASON)


def _guard_manager_permission(raw: list[str], user: User, farm: Farm) -> None:
    if user.id != farm.owner_id and "team.manage" in raw:
        raise HTTPException(
            status_code=403, detail="Only the farm owner can grant team management."
        )


async def _member_count(db: AsyncSession, role_id: int) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(FarmMembership)
        .join(User, User.id == FarmMembership.user_id)
        .where(FarmMembership.role_id == role_id, User.deleted_at.is_(None))
    )
    return result.scalar_one()


async def _lock_farm_provisioning(db: AsyncSession, farm: Farm) -> None:
    """Take the per-farm serialization lock for team/role provisioning.

    Deliberately an ADVISORY lock, not `SELECT farms.id ... FOR UPDATE`.
    Every farm-scoped child insert — a weight record, a feed dispense, a
    finance transaction, and the idempotency claim these routes make
    themselves — takes FOR KEY SHARE on that same Farm row, so a FOR UPDATE
    held for the rest of the request transaction serializes *all* tenant
    writes, not just the counted resource. A transaction-scoped advisory lock
    self-conflicts exactly like the row lock did (so the ceilings stay real
    bounds) and never conflicts with an FK key-share lock. It is acquired
    before the compatible parent KEY SHARE pin below, and that pin is never
    upgraded, so distinct idempotency keys still cannot deadlock each other.
    """
    await db.execute(
        select(
            func.pg_advisory_xact_lock(literal(TEAM_PROVISIONING_LOCK_NAMESPACE), literal(farm.id))
        )
    )
    # Legacy repair serializes its missing-preset decision with Farm FOR
    # UPDATE, not this application advisory lock. Pin the parent only after the
    # advisory mutex so a repair that was already in flight commits before our
    # capacity COUNT. FOR KEY SHARE is compatible with ordinary farm-child
    # inserts (including the idempotency claim) and therefore does not restore
    # the tenant-wide write serialization the advisory lock replaced.
    await db.execute(
        select(Farm.id).where(Farm.id == farm.id).with_for_update(read=True, key_share=True)
    )


async def _guard_farm_capacity(
    db: AsyncSession, farm: Farm, *, model: type[FarmMembership] | type[Role], limit: int
) -> None:
    """Serialize per-farm count-and-create operations.

    A plain COUNT followed by INSERT is raceable: simultaneous requests could
    all observe one free slot. The provisioning lock makes the configured
    ceiling an actual concurrency-safe bound without taking a table-wide lock.
    """
    await _lock_farm_provisioning(db, farm)
    if model is FarmMembership:
        count_statement = (
            select(func.count())
            .select_from(FarmMembership)
            .join(User, User.id == FarmMembership.user_id)
            .where(FarmMembership.farm_id == farm.id, User.deleted_at.is_(None))
        )
    else:
        count_statement = (
            select(func.count())
            .select_from(Role)
            .where(Role.farm_id == farm.id, Role.deleted_at.is_(None))
        )
    count = (await db.execute(count_statement)).scalar_one()
    if count >= limit:
        reason = TEAM_CAPACITY_REASON if model is FarmMembership else ROLE_CAPACITY_REASON
        raise standing_quota(detail=reason)


def _clean_permissions(raw: list[str], allowed: set[str], *, preserve: set[str]) -> list[str]:
    """Apply only permissions the editor controls, preserving the rest."""
    # ``preserve`` is the role's existing grant set and is always supplied; the old ``or set()``
    # fallback decided nothing for any input (an empty set joins identically) — removed as dead
    # code.
    chosen = ({code for code in raw if code in ALL_PERMISSIONS} & allowed) | (preserve - allowed)
    for action, required_view in PERMISSION_DEPENDENCIES.items():
        if action in chosen and required_view not in chosen:
            raise HTTPException(
                status_code=400,
                detail=f"Permission '{action}' requires '{required_view}'.",
            )
    return [code for _group, codes in PERMISSION_GROUPS for code in codes if code in chosen]


@router.get("")
async def team_page(
    db: DbSession, user: CurrentUser, farm: CurrentFarm, perms: TEAM_PERM
) -> TeamOut:
    settings = get_settings()
    other_membership = aliased(FarmMembership)
    membership_rows = await db.execute(
        select(
            FarmMembership,
            select(Farm.id)
            .where(Farm.owner_id == FarmMembership.user_id)
            .exists()
            .label("owns_farm"),
            select(other_membership.id)
            .where(
                other_membership.user_id == FarmMembership.user_id,
                other_membership.farm_id != farm.id,
            )
            .exists()
            .label("has_other_membership"),
        )
        .options(selectinload(FarmMembership.user), selectinload(FarmMembership.role))
        .join(User, User.id == FarmMembership.user_id)
        .where(FarmMembership.farm_id == farm.id, User.deleted_at.is_(None))
        .order_by(FarmMembership.is_active.desc(), FarmMembership.id)
        .limit(settings.max_team_members_per_farm + 1)
    )
    rows = membership_rows.all()
    if len(rows) > settings.max_team_members_per_farm:
        raise lifecycle_conflict(detail=TEAM_RESPONSE_OVERFLOW_REASON)
    memberships = [row[0] for row in rows]
    roles = list(
        (
            await db.execute(
                select(Role)
                .where(Role.farm_id == farm.id, Role.deleted_at.is_(None))
                .order_by(Role.id)
                .limit(settings.max_roles_per_farm + 1)
            )
        ).scalars()
    )
    if len(roles) > settings.max_roles_per_farm:
        raise lifecycle_conflict(detail=ROLE_RESPONSE_OVERFLOW_REASON)
    member_counts = {role.id: 0 for role in roles}
    for m in memberships:
        if m.role_id in member_counts:
            member_counts[m.role_id] += 1
    return TeamOut(
        memberships=[
            _membership_out(
                row[0],
                _reset_password_policy(
                    row[0], owns_farm=bool(row[1]), has_other_membership=bool(row[2])
                ),
                user,
                farm,
            )
            for row in rows
        ],
        roles=[_role_out(role, member_counts[role.id]) for role in roles],
        permission_groups=[PermissionGroupOut(group=g, codes=c) for g, c in PERMISSION_GROUPS],
        permission_labels=dict(PERMISSIONS),
        # Owner only: answering a role-change notice is the farm owner's call
        # (an access review); a delegated team admin never sees one.
        role_changes=(
            [
                RoleChangeNoticeOut(
                    notice_id=notice.notice_id,
                    role_id=notice.role_id,
                    kind="manager_plan_and_money",
                    removed_permissions=list(notice.removed_permissions),
                    missing_permissions=list(notice.missing_permissions),
                    give_back_description=notice.give_back_description,
                )
                for notice in await open_notices(db, farm.id, roles)
            ]
            if user.id == farm.owner_id
            else []
        ),
    )


# ---------------------------------------------------------------------------
# Workers
# ---------------------------------------------------------------------------
@router.post("/workers", status_code=201)
async def create_worker(
    prepared: PreparedWorkerCreateDep,
    response: Response,
    db: DbSession,
    idempotency_key: IdempotencyKey = None,
) -> MembershipOut:
    """Provision a new worker account owned by this farm.

    A pre-existing global account is always refused. Supporting those users
    safely requires an invitation that they explicitly accept while signed in
    (or through a verified one-time email link); silent enrollment is an
    account-takeover primitive because farm managers can reset provisioned
    worker passwords.
    """
    async with _serialize_worker_idempotency(
        farm_id=prepared.farm_id,
        actor_id=prepared.actor_id,
        key=idempotency_key,
    ):
        return await _create_worker_after_idempotency_gate(
            prepared=prepared,
            response=response,
            db=db,
            idempotency_key=idempotency_key,
        )


async def _create_worker_after_idempotency_gate(
    *,
    prepared: PreparedWorkerCreate,
    response: Response,
    db: AsyncSession,
    idempotency_key: str | None,
) -> MembershipOut:
    payload = prepared.payload
    replay: MembershipOut | None = None
    try:
        user, farm = await _reauthorize_prepared_owner(
            db,
            actor_id=prepared.actor_id,
            actor_token_version=prepared.actor_token_version,
            actor_family_id=prepared.actor_family_id,
            farm_id=prepared.farm_id,
        )
        # Resolve an already-committed response before mutable password,
        # capacity, or role policy. The lookup is read-only and the enclosing
        # authorization transaction is rolled back before Argon work.
        if idempotency_key is not None:
            replay = await replay_idempotent_if_committed(
                db,
                http_response=response,
                key=idempotency_key,
                farm_id=farm.id,
                actor_id=user.id,
                operation="team.workers.create",
                payload=payload,
                path_identity={},
                response_type=MembershipOut,
            )
        if replay is None:
            # Exactly one credential per worker. An owner-chosen password is
            # force-rotated through the must-change fence; a tablet PIN is
            # fence-free by design (deps.py would otherwise lock the account
            # off the tablet). Allowing BOTH would leave an owner-chosen,
            # never-rotated password live on a PIN-usable account; allowing
            # NEITHER mints a worker nobody can sign in as.
            if (payload.password is None) == (payload.pin is None):
                raise HTTPException(
                    status_code=400,
                    detail="Give the worker exactly one credential: a password or a tablet PIN.",
                )
            if payload.password is not None:
                error = password_policy_error(payload.password)
                if error:
                    raise HTTPException(status_code=400, detail=error)
            if payload.pin is not None:
                _validate_worker_pin(payload.pin)
            await _preflight_worker_create(db, farm, payload)
    finally:
        # Releases the User FOR SHARE pin and every connection before the
        # memory-hard password operation starts, including on replay/conflict.
        await db.rollback()

    if replay is not None:
        return replay

    if payload.password is not None:
        password_hash = await _hash_team_password(
            payload.password,
            actor_id=prepared.actor_id,
        )
    else:
        # PIN-only worker: users.password_hash is NOT NULL, so store the hash
        # of an unguessable random secret — the web password flow can never
        # succeed for this account. The owner can still grant one later via
        # reset-password (which re-arms the must-change fence).
        password_hash = await _hash_team_password(
            secrets.token_urlsafe(32),
            actor_id=prepared.actor_id,
        )
    # The PIN rides the same per-owner Argon admission as the password; a
    # PIN-provisioned worker skips the must-change-password fence because the
    # tablet has no password-rotation surface (deps.py would otherwise lock
    # the account out of every domain route).
    pin_hash = (
        await _hash_team_password(payload.pin, actor_id=prepared.actor_id)
        if payload.pin is not None
        else None
    )
    # Revocation, ownership transfer, role deletion, and capacity are all
    # rechecked after off-transaction preparation before mutation.
    user, farm = await _reauthorize_prepared_owner(
        db,
        actor_id=prepared.actor_id,
        actor_token_version=prepared.actor_token_version,
        actor_family_id=prepared.actor_family_id,
        farm_id=prepared.farm_id,
    )

    async def mutate() -> MembershipOut:
        await _guard_farm_capacity(
            db,
            farm,
            model=FarmMembership,
            limit=get_settings().max_team_members_per_farm,
        )
        email = payload.email  # normalized by EmailMixin (strip/lower, shape-checked)
        try:
            role = await _get_role(db, farm, payload.role_id, for_share=True)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise HTTPException(status_code=400, detail="Pick a valid role.") from None
            raise
        # No _guard_role_scope call here: worker creation is owner-only
        # (_prepare_worker_create rejects every non-owner), and the guard is a
        # no-op for the owner anyway. Passing ALL_PERMISSIONS as the ceiling
        # made it doubly vacuous — dead code that reads like a live RBAC
        # control is worse than none, so the real guard stays on the
        # role-reassignment paths where a delegated manager can actually reach it.
        _guard_manager_role(role, user, farm)
        worker = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if worker is not None:
            # One response for owner, worker, and otherwise unaffiliated
            # accounts: do not turn team management into an account/tenant
            # enumeration API.
            raise HTTPException(status_code=400, detail=CANT_ADD_TO_TEAM)

        worker = User(
            email=email,
            name=(payload.name or "").strip() or None,
            password_hash=password_hash,
            # Owner-provisioned credential: force the holder's first-change
            # rotation before any domain mutation. A PIN alongside the
            # password does NOT waive the fence — only a PIN-only worker
            # (no password to rotate) skips it; the tablet surface has no
            # password-rotation UI and deps.py would otherwise lock the
            # account out of every domain route.
            must_change_password=bool(payload.password),
        )
        db.add(worker)
        try:
            await db.flush()
        except IntegrityError:  # account registered/provisioned concurrently
            raise HTTPException(status_code=400, detail=CANT_ADD_TO_TEAM) from None

        membership = FarmMembership(
            farm_id=farm.id,
            user_id=worker.id,
            role_id=role.id,
            is_active=True,
            account_provisioned_by_farm=True,
            pin_hash=pin_hash,
            pin_updated_at=utcnow() if pin_hash is not None else None,
        )
        db.add(membership)
        try:
            await db.flush()
        except IntegrityError:  # defensive external-writer race
            raise HTTPException(status_code=400, detail=CANT_ADD_TO_TEAM) from None
        # The security event rides inside the mutation so an idempotent REPLAY of a committed
        # creation does not log a second "provisioned" event for the one worker that exists.
        _audit_event(
            db,
            "team.worker.create",
            farm_id=farm.id,
            actor_id=user.id,
            summary="provisioned worker account with must-change credential",
            targets={
                "membership_id": membership.id,
                "user_id": worker.id,
                "role_id": role.id,
            },
        )
        return MembershipOut(
            id=membership.id,
            user_id=worker.id,
            email=worker.email,
            name=worker.name,
            role_id=role.id,
            role_name=role.name,
            is_active=membership.is_active,
            can_reset_password=True,
            reset_password_block_reason=None,
            pin_set=pin_hash is not None,
        )

    # Only a keyed HMAC-SHA-256 request fingerprint is persisted; neither the
    # raw password nor its Argon hash enters the idempotency record/response.
    # PostgreSQL still arbitrates a cross-process race after preparation.
    await _lock_farm_provisioning(db, farm)
    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="team.workers.create",
        payload=payload,
        path_identity={},
        success_status=201,
        response_type=MembershipOut,
        mutate=mutate,
    )


@router.post("/workers/{membership_id}/role")
async def change_role(
    payload: RoleChangeIn,
    membership_id: int,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> MembershipOut:
    if user.id != farm.owner_id:
        preflight_membership = await _get_membership(db, farm, membership_id)
        if preflight_membership.user_id == user.id:
            raise HTTPException(status_code=400, detail="You cannot change your own role.")
        _guard_peer_manager(preflight_membership, user, farm)
        try:
            preflight_role = await _get_role(db, farm, payload.role_id)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise HTTPException(status_code=400, detail="Pick a valid role.") from None
            raise
        _guard_manager_role(preflight_role, user, farm)
        _guard_role_scope(preflight_membership.role, perms, user, farm)
        _guard_role_scope(preflight_role, perms, user, farm)
    # Same self-service guard as the status endpoint: holding team.manage
    # must not let a worker promote his own membership to a richer role.
    membership = await _locked_membership(
        db,
        farm,
        user,
        membership_id,
        self_service_detail="You cannot change your own role.",
    )
    try:
        role = await _get_role(db, farm, payload.role_id, for_share=True)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(status_code=400, detail="Pick a valid role.") from None
        raise
    _guard_manager_role(role, user, farm)
    _guard_role_scope(membership.role, perms, user, farm)
    _guard_role_scope(role, perms, user, farm)
    previous_role_id = membership.role_id
    membership.role = role
    _audit_event(
        db,
        "team.worker.role_change",
        farm_id=farm.id,
        actor_id=user.id,
        summary="reassigned worker role",
        targets={
            "membership_id": membership.id,
            "user_id": membership.user_id,
            "from_role_id": previous_role_id,
            "to_role_id": role.id,
        },
    )
    await db.commit()
    return _membership_out(
        membership,
        await _reset_password_policy_for_membership(db, membership),
        user,
        farm,
    )


@router.put("/workers/{membership_id}/status")
async def set_worker_status(
    payload: WorkerStatusIn,
    membership_id: int,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> MembershipOut:
    if user.id != farm.owner_id:
        preflight_membership = await _get_membership(db, farm, membership_id)
        if preflight_membership.user_id == user.id:
            raise HTTPException(
                status_code=400,
                detail="You cannot deactivate your own membership.",
            )
        _guard_peer_manager(preflight_membership, user, farm)
        _guard_role_scope(preflight_membership.role, perms, user, farm)
    membership = await _locked_membership(
        db,
        farm,
        user,
        membership_id,
        self_service_detail="You cannot deactivate your own membership.",
    )
    _guard_role_scope(membership.role, perms, user, farm)
    was_active = membership.is_active
    membership.is_active = payload.is_active
    # This is a farm-local authorization change, not an account security
    # event. Every personal Task already retains its role fallback, so no
    # history rewrite is needed; role peers gain operational fallback only
    # while this membership is inactive. Assigning the requested value makes
    # transport/application retries a no-op instead of a second inversion.
    revoked_pin_sessions = 0
    if not membership.is_active:
        # security-13: a deactivated membership's tablet sessions end for
        # good. Refresh and every request refuse them only while the
        # membership stays inactive, so without this a reactivation (often
        # the next day, PIN unchanged) would sign a stolen shed tablet back
        # in under this worker. PIN families belong to this one membership
        # on this one farm, so the revocation stays tenant-local: the
        # account's password sessions, its other farms and its access
        # generation are untouched, and the worker signs in again with the
        # same PIN after reactivation. A retry finds nothing left (no PIN
        # sign-in or refresh succeeds while inactive). Lock order is the
        # helper's Membership -> User -> RefreshSession: the membership is
        # held FOR NO KEY UPDATE and its User FOR SHARE by _locked_membership,
        # so a racing tablet refresh or PIN sign-in (Membership FOR SHARE
        # first) either commits its row before this UPDATE reads, or waits
        # and then finds the membership inactive.
        revoked_pin_sessions = await revoke_membership_pin_sessions(
            db,
            user_id=membership.user_id,
            farm_id=farm.id,
            membership_id=membership.id,
        )
    _audit_event(
        db,
        "team.worker.status_change",
        farm_id=farm.id,
        actor_id=user.id,
        summary="set worker membership active flag",
        targets={
            "membership_id": membership.id,
            "user_id": membership.user_id,
            "from_is_active": was_active,
            "to_is_active": membership.is_active,
            "revoked_pin_sessions": revoked_pin_sessions,
        },
    )
    await db.commit()
    return _membership_out(
        membership,
        await _reset_password_policy_for_membership(db, membership),
        user,
        farm,
    )


@router.post("/workers/{membership_id}/reset-password")
async def reset_password(
    prepared: PreparedPasswordResetDep,
    membership_id: int,
    response: Response,
    db: DbSession,
    idempotency_key: IdempotencyKey = None,
) -> MembershipOut:
    """Owner-only reset of a global account this farm demonstrably provisioned."""

    async def mutate() -> MembershipOut:
        user, farm = await _reauthorize_prepared_owner(
            db,
            actor_id=prepared.actor_id,
            actor_token_version=prepared.actor_token_version,
            actor_family_id=prepared.actor_family_id,
            farm_id=prepared.farm_id,
        )
        # Owner-only variant of the lifecycle lock bundle: no self-service guard
        # (password-reset eligibility excludes owners) and no shared User pin — this route takes
        # the stronger FOR UPDATE User row lock itself below, because it rewrites
        # that row, and must keep its own distinct 400 on a vanished account.
        membership = await _locked_membership(db, farm, user, membership_id, pin_user=False)
        # Serialize with farm creation and new foreign-key affiliations before the
        # eligibility query; otherwise an account could gain a global affiliation
        # between the check and the password rewrite.
        locked_user = (
            await db.execute(
                select(User)
                .where(User.id == membership.user_id, User.deleted_at.is_(None))
                # _get_membership selectinloads this exact User, so the row is
                # already in the identity map with its pre-lock column values.
                # Without populate_existing the ORM hands back that stale instance
                # and `token_version += 1` below increments a value the locked
                # SELECT was taken to re-read — a lost update that can re-write the
                # version a concurrent change-password just committed and leave the
                # revoked worker holding a still-valid access token.
                .execution_options(populate_existing=True)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if locked_user is None:
            raise HTTPException(status_code=400, detail="Worker account no longer exists")
        reset_policy = await _reset_password_policy_for_membership(db, membership)
        if not reset_policy[0]:
            raise HTTPException(status_code=400, detail=reset_policy[1])
        locked_user.password_hash = prepared.password_hash
        locked_user.token_version += 1
        # Owner chose this password; the worker must rotate it before acting.
        locked_user.must_change_password = True
        await revoke_user_sessions(db, membership.user_id)
        await db.flush()
        _audit_event(
            db,
            "team.worker.password_reset",
            farm_id=farm.id,
            actor_id=user.id,
            summary="reset provisioned worker credential and revoked sessions",
            targets={
                "membership_id": membership.id,
                "user_id": membership.user_id,
            },
        )
        return _membership_out(membership, reset_policy, user, farm)

    # Same keyed-HMAC fingerprint contract as reset-pin: the raw password never enters the
    # idempotency record or its response, and a network-lost first response replays instead of
    # forcing the owner through a second Argon rotation.
    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=prepared.farm_id,
        actor_id=prepared.actor_id,
        operation="team.workers.reset-password",
        payload=prepared.payload,
        path_identity={"membership_id": membership_id},
        success_status=200,
        response_type=MembershipOut,
        mutate=mutate,
    )


@router.post("/workers/{membership_id}/reset-pin", status_code=200)
async def reset_pin(
    prepared: PreparedPinResetDep,
    membership_id: int,
    response: Response,
    db: DbSession,
    idempotency_key: IdempotencyKey = None,
) -> MembershipOut:
    """Owner-only set/rotation of one membership's tablet PIN.

    The PIN is this farm's credential for one active, non-owner membership
    (security-01). Rotating it always ends that membership's tablet sessions,
    so a borrowed tablet signed in under the old PIN stops working at once.
    How far beyond that it reaches depends on who controls the account: when
    this farm provisioned it and it has no other farm (the password-reset
    rule), the whole account is signed out, as a password reset does.
    Otherwise the account belongs to its holder (they own or work on another
    farm, or this farm did not create it), and only this membership's PIN
    sessions end; its password sessions, other farms and access generation
    are left alone.
    """
    if membership_id != prepared.membership_id:
        raise HTTPException(status_code=400, detail="Path and body disagree about the worker.")

    async def mutate() -> MembershipOut:
        user, farm = await _reauthorize_prepared_owner(
            db,
            actor_id=prepared.actor_id,
            actor_token_version=prepared.actor_token_version,
            actor_family_id=prepared.actor_family_id,
            farm_id=prepared.farm_id,
        )
        # The reauthorized actor is the farm owner, so the self-service guard
        # is the owner refusal. It runs before any User lock: an owner target
        # never reaches the FOR UPDATE below on the actor's own row, which the
        # actor holds FOR SHARE (no lock upgrade, so no upgrade deadlock).
        membership = await _locked_membership(
            db,
            farm,
            user,
            prepared.membership_id,
            self_service_detail=PIN_RESET_OWNER_REASON,
        )
        # Serialize with farm creation and new affiliations before the
        # eligibility query, exactly as reset-password does; otherwise the
        # account could gain a farm between the check and the revocation.
        locked_user = (
            await db.execute(
                select(User)
                .where(User.id == membership.user_id, User.deleted_at.is_(None))
                .execution_options(populate_existing=True)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if locked_user is None:
            raise HTTPException(status_code=400, detail="Worker account no longer exists")
        # Both refusals again under the locks: a deactivation that committed
        # while the PIN was hashing is seen here.
        refusal = _pin_reset_refusal(membership, farm)
        if refusal is not None:
            raise HTTPException(status_code=400, detail=refusal)
        reset_policy = await _reset_password_policy_for_membership(db, membership)
        account_wide = reset_policy[0]
        membership.pin_hash = prepared.pin_hash
        membership.pin_updated_at = utcnow()
        if account_wide:
            locked_user.token_version += 1
            revoked = await revoke_user_sessions(db, membership.user_id)
        else:
            # PIN bearers die on their next request (their family is revoked),
            # and an in-flight PIN sign-in fails its locked pin_hash recheck.
            revoked = await revoke_membership_pin_sessions(
                db,
                user_id=membership.user_id,
                farm_id=farm.id,
                membership_id=membership.id,
            )
        await db.flush()
        _audit_event(
            db,
            "team.worker.pin_reset",
            farm_id=farm.id,
            actor_id=user.id,
            summary=(
                "rotated worker tablet PIN and revoked the account's sessions"
                if account_wide
                else "rotated worker tablet PIN and revoked this membership's tablet sessions"
            ),
            targets={
                "membership_id": membership.id,
                "user_id": membership.user_id,
                "revocation_scope": "account" if account_wide else "membership_pin",
                "revoked_sessions": revoked,
            },
        )
        return _membership_out(membership, reset_policy, user, farm)

    # Same keyed-HMAC fingerprint contract as the password-bearing create
    # (the raw PIN never enters the idempotency record or its response).
    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=prepared.farm_id,
        actor_id=prepared.actor_id,
        operation=PIN_RESET_OPERATION,
        payload=WorkerPinResetIn(pin=prepared.raw_pin),
        path_identity={"membership_id": prepared.membership_id},
        success_status=200,
        response_type=MembershipOut,
        mutate=mutate,
    )


@router.get("/workers/{membership_id}/notifications")
async def get_notification_prefs(
    membership_id: int,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> NotificationPrefsOut | None:
    """The membership's notification preferences, or null when unset."""
    membership = await _get_membership(db, farm, membership_id)
    recipient = (
        await db.execute(
            select(NotificationRecipient).where(
                NotificationRecipient.farm_id == farm.id,
                NotificationRecipient.membership_id == membership.id,
            )
        )
    ).scalar_one_or_none()
    if recipient is None:
        return None
    return _prefs_out(recipient)


@router.put("/workers/{membership_id}/notifications")
async def set_notification_prefs(
    membership_id: int,
    payload: NotificationPrefsIn,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> NotificationPrefsOut:
    """Owner-only create/update of one membership's notification channel.

    Notifications reach a farm's people through numbers the OWNER controls;
    a delegated team manager may view but not edit them.
    """
    if user.id != farm.owner_id:
        raise HTTPException(status_code=403, detail=RESET_PASSWORD_OWNER_ONLY_REASON)
    membership = await _get_membership(db, farm, membership_id)
    recipient = (
        await db.execute(
            select(NotificationRecipient).where(
                NotificationRecipient.farm_id == farm.id,
                NotificationRecipient.membership_id == membership.id,
            )
        )
    ).scalar_one_or_none()
    if recipient is None:
        recipient = NotificationRecipient(
            farm_id=farm.id, membership_id=membership.id, phone=payload.phone
        )
        db.add(recipient)
    recipient.phone = payload.phone
    recipient.daily_digest = payload.daily_digest
    recipient.screening_flags = payload.screening_flags
    recipient.kidding_watch = payload.kidding_watch
    recipient.overdue_critical = payload.overdue_critical
    recipient.feed_reorder = payload.feed_reorder
    recipient.movement_restriction = payload.movement_restriction
    recipient.verified = payload.verified
    _audit_event(
        db,
        "team.worker.notification_prefs",
        farm_id=farm.id,
        actor_id=user.id,
        summary="updated worker notification preferences",
        # The worker's phone number is PII: only ids belong in this stream.
        targets={"membership_id": membership.id},
    )
    await db.commit()
    return _prefs_out(recipient)


def _prefs_out(recipient: NotificationRecipient) -> NotificationPrefsOut:
    return NotificationPrefsOut(
        membership_id=recipient.membership_id,
        phone=recipient.phone,
        daily_digest=recipient.daily_digest,
        screening_flags=recipient.screening_flags,
        kidding_watch=recipient.kidding_watch,
        overdue_critical=recipient.overdue_critical,
        feed_reorder=recipient.feed_reorder,
        movement_restriction=recipient.movement_restriction,
        verified=recipient.verified,
    )


# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------
@router.post("/roles", status_code=201)
async def create_role(
    payload: RoleIn,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> RoleOut:
    await _guard_farm_capacity(
        db,
        farm,
        model=Role,
        limit=get_settings().max_roles_per_farm,
    )
    _guard_manager_permission(payload.permissions, user, farm)
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required.")
    clash = (
        (
            await db.execute(
                select(Role).where(
                    Role.farm_id == farm.id,
                    Role.name == name,
                    Role.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .first()
    )
    if clash is not None:
        raise HTTPException(status_code=400, detail="A role with that name already exists.")
    role = Role(
        farm_id=farm.id,
        code=None,
        name=name,
        description=(payload.description or "").strip() or None,
        permissions=json.dumps(_clean_permissions(payload.permissions, perms, preserve=set())),
    )
    db.add(role)
    try:
        await db.flush()
        _audit_event(
            db,
            "team.role.create",
            farm_id=farm.id,
            actor_id=user.id,
            summary="created custom role",
            targets={"role_id": role.id},
        )
        await db.commit()
    except IntegrityError:  # concurrent create with the same name
        await db.rollback()
        raise HTTPException(
            status_code=400, detail="A role with that name already exists."
        ) from None
    return _role_out(role, 0)


@router.put("/roles/{role_id}")
async def update_role(
    payload: RoleUpdateIn,
    role_id: int,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> RoleOut:
    if user.id != farm.owner_id:
        preflight_role = await _get_role(db, farm, role_id)
        _guard_manager_role(preflight_role, user, farm)
        _guard_role_scope(preflight_role, perms, user, farm)
    role = await _get_role(db, farm, role_id, for_update=True)
    _guard_manager_role(role, user, farm)
    _guard_role_scope(role, perms, user, farm)
    if role.revision != payload.expected_revision:
        raise stale_state_conflict(
            detail="This role changed since you opened it; refresh before saving.",
        )
    _guard_manager_permission(payload.permissions, user, farm)
    name = payload.name.strip()
    clash = (
        (
            await db.execute(
                select(Role)
                .where(Role.farm_id == farm.id, Role.name == name, Role.id != role.id)
                .where(Role.deleted_at.is_(None))
            )
        )
        .scalars()
        .first()
    )
    if not name or clash is not None:
        raise HTTPException(
            status_code=400, detail="Name is required and must be unique on this farm."
        )
    cleaned = _clean_permissions(payload.permissions, perms, preserve=role.permission_set())
    description = (payload.description or "").strip() or None
    if role.code == "MANAGER":
        # One of the app's own Farm Manager texts (the editor pre-fills the
        # stored one) becomes the text true of the saved permissions, for any
        # editor; words someone typed are kept (ui-bug-01).
        description = normalise_manager_description(description, cleaned)
    role.name = name
    role.description = description
    role.permissions = json.dumps(cleaned)
    role.revision += 1
    _audit_event(
        db,
        "team.role.update",
        farm_id=farm.id,
        actor_id=user.id,
        summary="updated role name/description/permissions",
        targets={"role_id": role.id, "revision": role.revision},
    )
    # The farm owner's save answers the role's open notices (Give back when
    # it holds every removed code again); a delegated team admin's never does.
    await settle_after_owner_role_update(db, farm=farm, user=user, role=role)
    try:
        await db.commit()
    except IntegrityError:  # concurrent rename collided with another role
        await db.rollback()
        raise HTTPException(
            status_code=400, detail="Name is required and must be unique on this farm."
        ) from None
    return _role_out(role, await _member_count(db, role.id))


@router.delete("/roles/{role_id}", status_code=204)
async def delete_role(
    role_id: int,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> Response:
    if user.id != farm.owner_id:
        preflight_role = await _get_role(db, farm, role_id)
        _guard_manager_role(preflight_role, user, farm)
        _guard_role_scope(preflight_role, perms, user, farm)
    # A full row lock also conflicts with FK KEY SHARE taken by a concurrently
    # spawned recurrence. The pending-duty guard below therefore sees either
    # the old occurrence or its committed successor; it cannot tombstone a
    # role in the gap and strand actionable work.
    role = await _get_role(db, farm, role_id, for_update=True)
    _guard_manager_role(role, user, farm)
    _guard_role_scope(role, perms, user, farm)
    if role.code in ROLE_PRESET_CODES:
        # Startup seeding re-creates presets, so deleting one would not stick.
        raise HTTPException(status_code=400, detail="Preset roles can't be deleted.")
    if await _member_count(db, role.id) > 0:
        raise HTTPException(
            status_code=400, detail="Role still has workers assigned — reassign them first."
        )
    actionable_task = (
        await db.execute(
            select(Task.id)
            .where(
                Task.farm_id == farm.id,
                Task.assigned_role_id == role.id,
                Task.requires_action_clause(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if actionable_task is not None:
        raise lifecycle_conflict(
            detail=(
                "Role still has actionable duties — complete, verify, reject, or skip them first."
            ),
        )
    role.deleted_at = utcnow()
    _audit_event(
        db,
        "team.role.delete",
        farm_id=farm.id,
        actor_id=user.id,
        summary="tombstoned custom role",
        targets={"role_id": role.id},
    )
    await db.commit()
    return Response(status_code=204)


@router.post("/role-changes/{notice_id}/dismiss", status_code=204)
async def dismiss_role_change(
    notice_id: int,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> Response:
    """Keep as is: the farm owner keeps a migrated role as it now is (owner only).

    An access review (ISO/IEC 27001:2022 A.5.18), recorded once as a
    team.role.change_notice_settled event. Keeping an already kept notice
    is a no-op success; a notice answered another way, or one whose role
    already holds everything it lost, is a 409. Keep raises the role's
    revision, so a role form or Give back opened before it is refused as
    stale.
    """
    if user.id != farm.owner_id:
        raise HTTPException(status_code=403, detail=ROLE_CHANGE_OWNER_ONLY_REASON)
    outcome = await keep(db, farm=farm, user=user, notice_id=notice_id)
    if outcome is KeepOutcome.NOT_FOUND:
        raise HTTPException(status_code=404, detail=ROLE_CHANGE_NOTICE_NOT_FOUND)
    if outcome is KeepOutcome.SETTLED_OTHERWISE:
        raise lifecycle_conflict(detail=ROLE_CHANGE_NOTICE_SETTLED)
    if outcome is KeepOutcome.KEPT:
        await db.commit()
    return Response(status_code=204)


# --- security-02: enrolled shared tablets ------------------------------------------
#
# "Set up this tablet" enrols the farm's shared tablet (POST), the Team page lists
# and revokes the farm's live tablets (GET, DELETE one, DELETE all), and the
# tablet's own "Manager: set this tablet up for another farm" (UI-046) finds its
# device in the list (this_device) and revokes it before it forgets its farm.
# Unpinning the shared device is a privileged function (OWASP ASVS 5.0 8.2.1,
# 8.3.1): every route needs team.manage (the owner holds it) and a password
# session, both checked here on the server.

# A farm's live enrolled tablets at most; re-enrolling a tablet replaces its device.
MAX_LIVE_TABLETS_PER_FARM = 50
TABLET_CAPACITY_REASON = (
    "This farm already has the most tablets it can set up; revoke an unused one on the Team page."
)
TABLET_PASSWORD_SESSION_REASON = (
    "Shared tablets are set up and revoked from a password sign-in, not a tablet PIN session."
)
TABLET_NOT_FOUND = "Tablet not found."


def _require_tablet_password_session(request: Request) -> None:
    """A tablet PIN session never enrols, lists or revokes devices, whatever its role."""
    scope = getattr(request.state, "authenticated_scope", None)
    if not isinstance(scope, SessionScope) or scope.origin != "PASSWORD":
        raise HTTPException(status_code=403, detail=TABLET_PASSWORD_SESSION_REASON)


def _tablet_out(
    device: TabletDevice, *, created_by: User | None, this_device: bool
) -> TabletDeviceOut:
    return TabletDeviceOut(
        id=device.id,
        farm_id=device.farm_id,
        label=device.label,
        created_at=device.created_at,
        created_by_name=created_by.display_name if created_by is not None else None,
        last_seen_at=device.last_seen_at,
        this_device=this_device,
    )


@router.post("/tablets", status_code=201)
async def enrol_tablet(
    payload: TabletDeviceCreateIn,
    request: Request,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> TabletDeviceOut:
    """Enrol this browser as one of the farm's shared tablets (security-02).

    The answer sets the tablet's device cookie: httpOnly, SameSite=Strict,
    host-bound in production, renewed by use. The worker roster then serves
    this tablet from a budget of its own, which nobody elsewhere can spend.
    A tablet that already holds a live device of this farm gets a new one and
    the old one is revoked. Owner or team.manage, password sessions only.
    """
    _require_tablet_password_session(request)
    # The same per-farm advisory lock as team provisioning makes the cap a real bound.
    await _lock_farm_provisioning(db, farm)
    now = utcnow()
    replaced_id: int | None = None
    presented = presented_tablet_token(request)
    if presented is not None:
        previous = (
            await db.execute(
                select(TabletDevice)
                .where(
                    TabletDevice.token_sha256 == tablet_token_digest(presented),
                    TabletDevice.farm_id == farm.id,
                    TabletDevice.revoked_at.is_(None),
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if previous is not None:
            previous.revoked_at = now
            replaced_id = previous.id
            await db.flush()
            _audit_event(
                db,
                "team.tablet.revoked",
                farm_id=farm.id,
                actor_id=user.id,
                summary="revoked a shared tablet's device credential (set up again)",
                targets={"tablet_id": previous.id, "replaced": True},
            )
    live = (
        await db.execute(
            select(func.count())
            .select_from(TabletDevice)
            .where(TabletDevice.farm_id == farm.id, live_tablet_clause(now))
        )
    ).scalar_one()
    if live >= MAX_LIVE_TABLETS_PER_FARM:
        raise standing_quota(detail=TABLET_CAPACITY_REASON)
    token = mint_tablet_token()
    device = TabletDevice(
        farm_id=farm.id,
        token_sha256=tablet_token_digest(token),
        label=payload.label,
        created_by_user_id=user.id,
        created_at=now,
    )
    db.add(device)
    await db.flush()
    _audit_event(
        db,
        "team.tablet.enrolled",
        farm_id=farm.id,
        actor_id=user.id,
        summary="enrolled a shared tablet for the worker roster",
        targets={"tablet_id": device.id, "replaced_tablet_id": replaced_id},
    )
    await db.commit()
    set_tablet_cookie(response, token)
    return _tablet_out(device, created_by=user, this_device=True)


@router.get("/tablets")
async def list_tablets(
    request: Request,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> TabletDeviceListOut:
    """The farm's live enrolled tablets, newest first (security-02).

    ``this_device`` marks the tablet whose own device cookie this request
    carries: the tablet's manager link revokes exactly that one. Owner or
    team.manage, password sessions only.
    """
    _require_tablet_password_session(request)
    presented = presented_tablet_token(request)
    presented_digest = tablet_token_digest(presented) if presented is not None else None
    rows = (
        await db.execute(
            select(TabletDevice, User)
            .outerjoin(User, User.id == TabletDevice.created_by_user_id)
            .where(TabletDevice.farm_id == farm.id, live_tablet_clause(utcnow()))
            .order_by(TabletDevice.created_at.desc(), TabletDevice.id.desc())
            .limit(MAX_LIVE_TABLETS_PER_FARM)
        )
    ).all()
    return TabletDeviceListOut(
        items=[
            _tablet_out(
                device,
                created_by=creator,
                this_device=presented_digest is not None
                and device.token_sha256 == presented_digest,
            )
            for device, creator in rows
        ]
    )


@router.delete("/tablets/{tablet_id}", status_code=204)
async def revoke_tablet(
    tablet_id: int,
    request: Request,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> Response:
    """Revoke one of the farm's enrolled tablets (security-02, UI-046).

    The tablet then shares the anonymous roster budget again; workers still
    sign in on it with their PINs. Revoking a tablet already revoked changes
    nothing and answers 204; another farm's tablet answers 404. Owner or
    team.manage, password sessions only.
    """
    _require_tablet_password_session(request)
    # Ids above the int4 PK ceiling cannot exist: 404, never an asyncpg DataError.
    if not 1 <= tablet_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail=TABLET_NOT_FOUND)
    device = (
        await db.execute(
            select(TabletDevice)
            .where(TabletDevice.id == tablet_id, TabletDevice.farm_id == farm.id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if device is None:
        raise HTTPException(status_code=404, detail=TABLET_NOT_FOUND)
    if device.revoked_at is None:
        device.revoked_at = utcnow()
        _audit_event(
            db,
            "team.tablet.revoked",
            farm_id=farm.id,
            actor_id=user.id,
            summary="revoked a shared tablet's device credential",
            targets={"tablet_id": device.id, "replaced": False},
        )
        await db.commit()
    return Response(status_code=204)


@router.delete("/tablets")
async def revoke_all_tablets(
    request: Request,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: TEAM_PERM,
) -> TabletRevokeAllOut:
    """Revoke every live enrolled tablet of the farm, for a lost or stolen one
    nobody can tell apart (security-02). Owner or team.manage, password
    sessions only."""
    _require_tablet_password_session(request)
    now = utcnow()
    revoked = list(
        (
            await db.execute(
                update(TabletDevice)
                .where(TabletDevice.farm_id == farm.id, live_tablet_clause(now))
                .values(revoked_at=now)
                .returning(TabletDevice.id)
            )
        ).scalars()
    )
    if revoked:
        _audit_event(
            db,
            "team.tablet.revoked_all",
            farm_id=farm.id,
            actor_id=user.id,
            summary="revoked every shared tablet's device credential",
            targets={"revoked": len(revoked)},
        )
        await db.commit()
    return TabletRevokeAllOut(revoked=len(revoked))
