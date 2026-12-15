"""Request-scoped dependencies: JWT auth, active farm (X-Farm-Id header),
and the RBAC authorization layer (membership, permissions, require_perm)."""

import hashlib
import re
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import ColumnElement, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from . import metrics
from .audit import note_transient_security_signal
from .core.config import get_settings
from .db import get_db
from .models import Farm, FarmMembership, RefreshSession, Role, User
from .models.core import TotpRecoveryCode
from .models.notifications import NotificationRecipient
from .permissions import ALL_PERMISSIONS
from .ratelimit import auth_limiter
from .schemas.common import MAX_INT32_ID, standing_quota
from .security import SessionScope, decode_access_claims_result
from .utils import utcnow

DbSession = Annotated[AsyncSession, Depends(get_db)]

INVALID_ACCESS_TOKEN_SCOPE = "access-token-invalid"
INVALID_LOGOUT_REFRESH_TOKEN_SCOPE = "logout-refresh-token-invalid"
INVALID_TOKEN_IP_LIMIT_MULTIPLIER = 10

# A real FastAPI security dependency keeps the runtime and OpenAPI contract in
# agreement. ``auto_error=False`` preserves this module's stable JSON 401s.
_bearer_scheme = HTTPBearer(auto_error=False)


def _unauthenticated(detail: str = "Not authenticated") -> HTTPException:
    return HTTPException(
        status_code=401,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def single_bearer_token(request: Request) -> str | None:
    """Return one canonical Bearer credential, never an ambiguous selection.

    Reverse proxies and ASGI servers are not required to select the same value
    from duplicate Authorization fields. Security-sensitive callers must
    therefore reject the whole credential set unless exactly one canonical
    compact-JWT value is present.
    """
    authorization_values = request.headers.getlist("authorization")
    if len(authorization_values) != 1:
        return None
    authorization = authorization_values[0]
    prefix = "Bearer "
    if not authorization.startswith(prefix):
        return None
    token = authorization[len(prefix) :]
    if not token or any(character.isspace() for character in token):
        return None
    return token


def guard_invalid_token_verification_budget(
    request: Request,
    scope: str,
    token_material: str,
) -> None:
    """Stop a previously classified bad JWT before another RSA verification.

    Authenticity is unknowable before decoding, so a shared-IP history must
    never reject a new token here: doing so lets attackers behind the same NAT
    turn valid/expired client credentials into 429s. The wider IP budget is
    consulted only after the presented token actually fails validation.
    """
    settings = get_settings()
    if not settings.auth_rate_limit_enabled:
        return
    token_key = hashlib.sha256(token_material.encode("utf-8")).hexdigest()
    attempts = settings.auth_rate_limit_max_attempts
    window = settings.auth_rate_limit_window_seconds
    if not auth_limiter.is_blocked(
        scope + "-token",
        token_key,
        attempts,
        window,
    ):
        return
    raise invalid_token_rate_error(request, scope)


def invalid_token_rate_error(_request: Request, scope: str) -> HTTPException:
    settings = get_settings()
    metrics.record_auth_rate_limit_rejection(scope)
    return HTTPException(
        status_code=429,
        detail="Too many invalid authentication attempts — please try again later.",
        headers={"Retry-After": str(settings.auth_rate_limit_window_seconds)},
    )


def record_invalid_token_verification(
    request: Request,
    scope: str,
    token_material: str,
) -> bool:
    """Record one classified-invalid JWT and report a saturated IP budget.

    Callers may turn ``True`` into a 429 for *this invalid request*. They must
    never carry the result forward to reject an unclassified future token.
    """
    settings = get_settings()
    if not settings.auth_rate_limit_enabled:
        return False
    ip_key = request.client.host if request.client else "unknown"
    token_key = hashlib.sha256(token_material.encode("utf-8")).hexdigest()
    attempts = settings.auth_rate_limit_max_attempts
    ip_attempts = attempts * INVALID_TOKEN_IP_LIMIT_MULTIPLIER
    window = settings.auth_rate_limit_window_seconds
    # Once the shared-IP bucket is full, another unique attacker token cannot
    # change this request's outcome. Preserve the saturated bucket without
    # allocating/churning a per-token key (the MFA/refresh invalid paths use
    # the same ordering). A future valid token is still decoded because the
    # pre-verification guard consults only that token's own classified history.
    if auth_limiter.is_blocked(scope + "-ip", ip_key, ip_attempts, window):
        auth_limiter.record(
            scope + "-ip",
            ip_key,
            window,
            max_attempts=ip_attempts,
        )
        return True
    auth_limiter.record(
        scope + "-token",
        token_key,
        window,
        max_attempts=attempts,
    )
    auth_limiter.record(
        scope + "-ip",
        ip_key,
        window,
        max_attempts=ip_attempts,
    )
    return auth_limiter.is_blocked(scope + "-ip", ip_key, ip_attempts, window)


async def current_user(
    request: Request,
    db: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
) -> User:
    # Preserve the established runtime contract: this API accepts the
    # canonical ``Bearer`` spelling only. HTTPBearer supplies the OpenAPI
    # security scheme, while this explicit check avoids silently changing
    # authorization behavior as part of that documentation fix.
    bearer_token = single_bearer_token(request)
    if (
        credentials is None
        or credentials.scheme != "Bearer"
        or bearer_token != credentials.credentials
    ):
        raise _unauthenticated("Missing bearer token")
    guard_invalid_token_verification_budget(request, INVALID_ACCESS_TOKEN_SCOPE, bearer_token)
    decoded = decode_access_claims_result(bearer_token)
    claims = decoded.claims
    if claims is None:
        if not decoded.expired:
            # Tampered/malformed signature attempts are distinct from normal
            # expiry, but the credential is fully attacker-controlled. Keep a
            # fixed-cardinality process counter plus a bounded periodic audit
            # projection: one append-only DB row (and commit) per novel token
            # would itself be a remote disk-write denial of service.
            note_transient_security_signal("auth.token.invalid")
            if record_invalid_token_verification(
                request,
                INVALID_ACCESS_TOKEN_SCOPE,
                bearer_token,
            ):
                raise invalid_token_rate_error(request, INVALID_ACCESS_TOKEN_SCOPE)
        raise _unauthenticated("Invalid or expired token")
    statement = select(User).where(User.id == claims.user_id)
    user = (await db.execute(statement)).scalar_one_or_none()
    if user is None or user.deleted_at is not None:
        raise _unauthenticated("Account no longer exists")
    if user.token_version != claims.token_version:
        # A signature-valid token from a revoked generation — password change/reset, account
        # deletion, or bearer logout. Reuse after those events is exactly the thief/forgotten-tab
        # pattern worth alerting on. A stolen or forgotten client can replay this token without
        # bound. Keep that hostile failure traffic in the fixed-cardinality counter; the credential
        # change that revoked it already has a durable event.
        await db.rollback()
        note_transient_security_signal("auth.token.version_mismatch")
        raise _unauthenticated("Session has been revoked")
    # The first lookup is deliberately lock-free. Unsafe tenant routes pin
    # their complete authorization bundle later, once CurrentFarm identifies
    # whether this principal is an owner or a worker. A worker must lock in
    # Membership -> User -> Role order, matching password reset and task
    # assignment; locking User here would invert that graph and deadlock a
    # reset against an in-flight worker mutation. Keep the signed value outside
    # the ORM identity map so the later populate-existing reload can compare
    # exactly what this request authenticated.
    request.state.authenticated_token_version = claims.token_version
    request.state.authenticated_scope = claims.scope
    request.state.authenticated_family_id = claims.family_id
    if claims.scope.origin == "PIN":
        # Identity/global routes cannot acquire authority through a tablet PIN.
        # Discover the matched route's complete dependency graph so a newly
        # added CurrentUser-only route is denied automatically.
        bootstrap = request.method == "GET" and request.url.path in {
            "/api/auth/me",
            "/api/auth/farms",
        }

        def has_farm_dependency(dependant: object) -> bool:
            if getattr(dependant, "call", None) is current_farm:
                return True
            return any(
                has_farm_dependency(child) for child in getattr(dependant, "dependencies", [])
            )

        session_cancel = request.method == "POST" and request.url.path == "/api/auth/logout-session"
        route = request.scope.get("route")
        if (
            not bootstrap
            and not session_cancel
            and (
                (
                    request.url.path.startswith("/api/auth/")
                    and request.url.path != "/api/auth/permissions"
                )
                or not has_farm_dependency(getattr(route, "dependant", None))
            )
        ):
            raise HTTPException(
                status_code=403,
                detail=(
                    "Tablet sessions cannot manage account or global resources; "
                    "sign in with your password."
                ),
            )
        if user.totp_state == "ACTIVE" or user.must_change_password:
            raise _unauthenticated("Password sign-in is required")
        if claims.scope.farm_id is None:
            raise _unauthenticated("Invalid tablet scope")
        membership = await active_membership(db, user.id, claims.scope.farm_id)
        if (
            membership is None
            or membership.id != claims.scope.membership_id
            or membership.pin_hash is None
        ):
            raise _unauthenticated("Tablet membership has been revoked")
    await require_live_authenticated_session(db, request, user)
    # Forced credential rotation: an owner-provisioned (or owner-reset)
    # password must be changed by its holder before any domain access. The
    # exemption is an explicit allowlist, NOT the whole /api/auth/ prefix:
    # the bootstrap routes the app shell needs to present the banner
    # (me/permissions/farm selector) and exactly the routes that rotate the
    # credential. Farm creation, account deletion and account export are
    # identity-level acts the provisioning owner must not perform with a
    # credential the worker has not yet taken sole possession of.
    if user.must_change_password and not _rotation_exempt(request.method, request.url.path):
        raise HTTPException(
            status_code=403,
            detail=(
                "This password was set by the farm owner — change it before "
                "using the farm (Account → Change password)."
            ),
        )
    return user


async def require_live_session_family(
    db: AsyncSession,
    user_id: int,
    family_id: str | None,
    scope: SessionScope,
) -> None:
    """Recheck the signed family under the caller's final User authorization lock."""
    if not isinstance(family_id, str):
        raise _unauthenticated("Session has been revoked")
    live = (
        await db.execute(
            select(RefreshSession.id)
            .where(
                RefreshSession.user_id == user_id,
                RefreshSession.family_id == family_id,
                RefreshSession.session_origin == scope.origin,
                RefreshSession.farm_id == scope.farm_id,
                RefreshSession.membership_id == scope.membership_id,
                RefreshSession.revoked_at.is_(None),
                RefreshSession.consumed_at.is_(None),
                RefreshSession.expires_at > utcnow(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if live is None:
        raise _unauthenticated("Session has been revoked")


async def require_live_authenticated_session(
    db: AsyncSession, request: Request, user: User
) -> None:
    scope = getattr(request.state, "authenticated_scope", None)
    family_id = getattr(request.state, "authenticated_family_id", None)
    if not isinstance(scope, SessionScope):
        raise _unauthenticated("Session has been revoked")
    await require_live_session_family(db, user.id, family_id, scope)


# Method-scoped exemption for the must-change-password fence. GET-only for
# the read routes: a POST to /api/auth/farms or DELETE /api/auth/account
# from a flagged credential stays fenced.
_ROTATION_EXEMPT_ALWAYS = frozenset(
    {
        "/api/auth/register",
        "/api/auth/login",
        "/api/auth/refresh",
        "/api/auth/logout",
        "/api/auth/logout-session",
        "/api/auth/me",
        "/api/auth/change-password",
    }
)
_ROTATION_EXEMPT_GET = frozenset(
    {
        "/api/auth/permissions",
        "/api/auth/farms",
    }
)


def _rotation_exempt(method: str, path: str) -> bool:
    if path in _ROTATION_EXEMPT_ALWAYS:
        return True
    return method.upper() == "GET" and path in _ROTATION_EXEMPT_GET


CurrentUser = Annotated[User, Depends(current_user)]


async def _revoke_refresh_rows(db: AsyncSession, *conditions: ColumnElement[bool]) -> int:
    """Revoke every unrevoked refresh row matching ``conditions``.

    Return how many signed-in sessions that ended: the refresh families that
    still had a live row (neither consumed by a rotation nor expired). Already
    consumed rotations are revoked too, so a replay of one is refused as
    revoked, but they are not counted again.
    """
    now = utcnow()
    revoked = (
        await db.execute(
            update(RefreshSession)
            .where(*conditions, RefreshSession.revoked_at.is_(None))
            .values(revoked_at=now)
            .returning(
                RefreshSession.family_id, RefreshSession.consumed_at, RefreshSession.expires_at
            )
        )
    ).all()
    return len(
        {
            family_id
            for family_id, consumed_at, expires_at in revoked
            if consumed_at is None and expires_at > now
        }
    )


async def revoke_user_sessions(db: AsyncSession, user_id: int) -> int:
    """Revoke every live refresh session the user holds (logout-everywhere:
    password change, an owner-initiated worker password reset, and a tablet-PIN
    rotation on an account the farm controls). The caller holds the User lock
    and commits. Returns the number of signed-in sessions ended."""
    return await _revoke_refresh_rows(db, RefreshSession.user_id == user_id)


async def revoke_membership_pin_sessions(
    db: AsyncSession, *, user_id: int, farm_id: int, membership_id: int
) -> int:
    """Revoke only the tablet-PIN refresh families of one farm membership.

    A farm controls its own tablet credential, not the global account: a
    PIN rotation on an account that also owns or works on another farm, or
    that this farm did not create, ends just these sessions (security-01).
    Their access tokens die on the next request, because
    ``require_live_authenticated_session`` finds the family revoked; the
    account's password sessions, its other farms and its access generation
    are untouched. The user_id filter keeps the statement on
    ix_refresh_sessions_user_created_id. Lock order is the caller's
    Membership -> User -> RefreshSession; the caller commits. Returns the
    number of signed-in tablet sessions ended.
    """
    return await _revoke_refresh_rows(
        db,
        RefreshSession.user_id == user_id,
        RefreshSession.session_origin == "PIN",
        RefreshSession.farm_id == farm_id,
        RefreshSession.membership_id == membership_id,
    )


async def revoke_session_family(
    db: AsyncSession, family_id: str, *, user_id: int | None = None
) -> int:
    """Revoke a whole rotation family: a consumed/revoked jti was presented
    again, i.e. a rotated-away refresh token was replayed (theft signal per
    RFC 6819 §5.2.2.3) — every descendant of the stolen token must die. The
    caller commits. Return the number of rows whose state actually changed so
    replay callers can avoid manufacturing duplicate append-only events for a
    family that was already revoked."""
    filters = [
        RefreshSession.family_id == family_id,
        RefreshSession.revoked_at.is_(None),
    ]
    if user_id is not None:
        filters.append(RefreshSession.user_id == user_id)
    result = await db.execute(
        update(RefreshSession)
        .where(*filters)
        .values(revoked_at=utcnow())
        .returning(RefreshSession.id)
    )
    return len(result.scalars().all())


async def purge_expired_refresh_sessions(
    db: AsyncSession,
    older_than_days: int = 30,
    *,
    batch_size: int,
) -> int:
    """Delete one finite, lock-skipping batch of retained expired sessions."""
    from datetime import timedelta

    if not 1 <= batch_size <= 10_000:
        raise ValueError("batch_size must be between 1 and 10000")
    cutoff = utcnow() - timedelta(days=older_than_days)
    candidate_ids = list(
        (
            await db.execute(
                select(RefreshSession.id)
                .where(RefreshSession.expires_at < cutoff)
                .order_by(RefreshSession.expires_at, RefreshSession.id)
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    if not candidate_ids:
        return 0
    # Materialize the finite locked set before DELETE. PostgreSQL may
    # re-evaluate a locking LIMIT subquery embedded in a data-modifying
    # statement and advance past the requested batch after rows change.
    removed = await db.execute(
        delete(RefreshSession)
        .where(RefreshSession.id.in_(candidate_ids))
        .returning(RefreshSession.id)
    )
    return len(removed.scalars().all())


async def deactivate_deleted_user_memberships(
    db: AsyncSession,
    *,
    batch_size: int,
) -> int:
    """Deactivate one finite batch of memberships belonging to tombstones.

    ``User.deleted_at`` is the immediate, authoritative authorization barrier.
    Membership rows remain durable FK/audit anchors and converge to inactive
    asynchronously, so deleting an account never scans or locks an identity's
    unbounded tenant history on the request path.
    """
    if not 1 <= batch_size <= 10_000:
        raise ValueError("batch_size must be between 1 and 10000")
    # Scrub legacy tombstones as well as newly deleted accounts. Each relation
    # has its own finite SKIP LOCKED cohort; no cascade can hide unbounded work.
    user_ids = list(
        (
            await db.execute(
                select(User.id)
                .where(
                    User.deleted_at.is_not(None),
                    or_(
                        User.totp_secret_enc.is_not(None),
                        User.totp_state.is_not(None),
                        User.totp_last_step.is_not(None),
                    ),
                )
                .order_by(User.id)
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    if user_ids:
        await db.execute(
            update(User)
            .where(User.id.in_(user_ids))
            .values(
                totp_secret_enc=None,
                totp_state=None,
                totp_last_step=None,
                must_change_password=False,
            )
        )
    recovery_ids = list(
        (
            await db.execute(
                select(TotpRecoveryCode.id)
                .join(
                    User,
                    User.id == TotpRecoveryCode.user_id,
                )
                .where(User.deleted_at.is_not(None))
                .order_by(TotpRecoveryCode.user_id, TotpRecoveryCode.id)
                .limit(batch_size)
                .with_for_update(skip_locked=True, of=TotpRecoveryCode)
            )
        ).scalars()
    )
    if recovery_ids:
        await db.execute(delete(TotpRecoveryCode).where(TotpRecoveryCode.id.in_(recovery_ids)))
    candidate_ids = list(
        (
            await db.execute(
                select(FarmMembership.id)
                .join(
                    User,
                    User.id == FarmMembership.user_id,
                )
                .where(
                    User.deleted_at.is_not(None),
                    or_(
                        FarmMembership.is_active.is_(True),
                        FarmMembership.pin_hash.is_not(None),
                        FarmMembership.pin_updated_at.is_not(None),
                    ),
                )
                .order_by(FarmMembership.user_id, FarmMembership.id)
                .limit(batch_size)
                .with_for_update(skip_locked=True, of=FarmMembership)
            )
        ).scalars()
    )
    if candidate_ids:
        await db.execute(
            update(FarmMembership)
            .where(FarmMembership.id.in_(candidate_ids))
            .values(
                is_active=False,
                pin_hash=None,
                pin_updated_at=None,
            )
        )
    recipient_ids = list(
        (
            await db.execute(
                select(NotificationRecipient.id)
                .join(
                    FarmMembership,
                    FarmMembership.id == NotificationRecipient.membership_id,
                )
                .join(User, User.id == FarmMembership.user_id)
                .where(
                    User.deleted_at.is_not(None),
                    NotificationRecipient.phone != "deleted",
                )
                .order_by(NotificationRecipient.id)
                .limit(batch_size)
                .with_for_update(skip_locked=True, of=NotificationRecipient)
            )
        ).scalars()
    )
    if recipient_ids:
        await db.execute(
            update(NotificationRecipient)
            .where(NotificationRecipient.id.in_(recipient_ids))
            .values(
                phone="deleted",
                verified=False,
                daily_digest=False,
                screening_flags=False,
                kidding_watch=False,
                overdue_critical=False,
                feed_reorder=False,
                movement_restriction=False,
            )
        )
    return len(candidate_ids)


async def active_membership(
    db: AsyncSession,
    user_id: int,
    farm_id: int,
) -> FarmMembership | None:
    """Load an active farm membership for the lock-free read path.

    Mutating-request authorization never calls this:
    it uses the stricter Membership -> User -> Role helpers below so password
    reset, tombstoning, deactivation, and permission edits serialize without
    a lock inversion.
    """
    active_role = (
        select(Role.id)
        .where(
            Role.id == FarmMembership.role_id,
            Role.farm_id == farm_id,
            Role.deleted_at.is_(None),
        )
        .exists()
    )
    statement = select(FarmMembership).where(
        FarmMembership.farm_id == farm_id,
        FarmMembership.user_id == user_id,
        FarmMembership.is_active.is_(True),
        active_role,
    )
    result = await db.execute(statement.options(selectinload(FarmMembership.role)))
    return result.scalar_one_or_none()


async def _lock_membership_row(
    db: AsyncSession,
    user_id: int,
    farm_id: int,
) -> FarmMembership | None:
    """Lock and reload one active membership, first in the auth lock graph."""
    return (
        await db.execute(
            select(FarmMembership)
            .where(
                FarmMembership.farm_id == farm_id,
                FarmMembership.user_id == user_id,
                FarmMembership.is_active.is_(True),
            )
            .execution_options(populate_existing=True)
            .with_for_update(read=True, of=FarmMembership)
        )
    ).scalar_one_or_none()


async def _pin_authenticated_user(
    db: AsyncSession,
    request: Request,
    user: User,
) -> User:
    """Pin and exactly revalidate the signed principal after prior locks."""
    expected_version = getattr(request.state, "authenticated_token_version", None)
    if not isinstance(expected_version, int):
        raise _unauthenticated("Session is no longer valid")
    locked_user = (
        await db.execute(
            select(User)
            .where(User.id == user.id)
            .execution_options(populate_existing=True)
            .with_for_update(read=True, of=User)
        )
    ).scalar_one_or_none()
    if locked_user is None or locked_user.deleted_at is not None:
        raise _unauthenticated("Account no longer exists")
    if locked_user.token_version != expected_version:
        raise _unauthenticated("Session has been revoked")
    scope = getattr(request.state, "authenticated_scope", SessionScope())
    if scope.origin == "PIN" and (
        locked_user.totp_state == "ACTIVE" or locked_user.must_change_password
    ):
        raise _unauthenticated("Password sign-in is required")
    await require_live_authenticated_session(db, request, locked_user)
    return locked_user


async def _lock_membership_role(
    db: AsyncSession,
    membership: FarmMembership,
    farm_id: int,
) -> Role | None:
    """Lock and reload the effective role last in the auth lock graph."""
    return (
        await db.execute(
            select(Role)
            .where(
                Role.id == membership.role_id,
                Role.farm_id == farm_id,
                Role.deleted_at.is_(None),
            )
            .execution_options(populate_existing=True)
            .with_for_update(read=True, of=Role)
        )
    ).scalar_one_or_none()


async def accessible_farms(db: AsyncSession, user: User) -> list[tuple[Farm, str | None]]:
    """(farm, role_name) pairs the user may work on: owned farms first
    (role None = owner), then active memberships.

    Current provisioning makes affiliation growth tiny, but imported/legacy
    identities may violate that assumption. Load at most ``cap + 1`` and fail
    explicitly on overflow rather than hydrating an unbounded tenant graph or
    silently omitting farms from the selector.
    """
    cap = get_settings().max_account_affiliations_per_response
    owned = list(
        (
            await db.execute(
                select(Farm).where(Farm.owner_id == user.id).order_by(Farm.id).limit(cap + 1)
            )
        ).scalars()
    )
    if len(owned) > cap:
        raise standing_quota(
            detail="Account has too many farm affiliations to return safely.",
        )
    pairs: list[tuple[Farm, str | None]] = [(farm, None) for farm in owned]
    remaining = cap - len(pairs)
    memberships = list(
        (
            await db.execute(
                select(FarmMembership)
                .join(Role, Role.id == FarmMembership.role_id)
                .options(selectinload(FarmMembership.farm), selectinload(FarmMembership.role))
                .where(
                    FarmMembership.user_id == user.id,
                    FarmMembership.is_active.is_(True),
                    Role.deleted_at.is_(None),
                )
                .order_by(FarmMembership.farm_id, FarmMembership.id)
                .limit(remaining + 1)
            )
        ).scalars()
    )
    if len(memberships) > remaining:
        raise standing_quota(
            detail="Account has too many farm affiliations to return safely.",
        )
    for membership in memberships:
        pairs.append((membership.farm, membership.role.name if membership.role else "Worker"))
    return pairs


async def current_farm(
    request: Request,
    db: DbSession,
    user: CurrentUser,
    # Required in the OpenAPI contract: the runtime always rejected
    # a missing header, but `Header() = None` declared it optional, lying to
    # every generated client. Missing now fails request validation (422)
    # before this dependency runs.
    x_farm_id: Annotated[str, Header()],
) -> Farm:
    # Tenant selection is an authorization input. Reverse proxies and ASGI
    # servers are not required to choose the same member from duplicate
    # headers, so never authorize a request under an ambiguous farm identity.
    if len(request.headers.getlist("x-farm-id")) != 1:
        raise HTTPException(status_code=400, detail="X-Farm-Id must be supplied exactly once")
    # Strict ASCII spelling (RT-B-4): Python's int() also accepts Unicode
    # digits ("٥"), "+5", " 5 " and "5_0" — spellings a WAF or edge validator
    # may treat as non-numeric, creating proxy/application disagreement on a
    # security-relevant header. Canonical [0-9]+ only.
    if not re.fullmatch(r"[0-9]+", x_farm_id):
        raise HTTPException(status_code=400, detail="X-Farm-Id must be an integer")
    # Keep the established leading-zero spelling without passing unbounded
    # input to int() (Python rejects thousands of digits before our range
    # guard). No valid selector below 2**62 has more than 19 significant digits.
    significant_digits = x_farm_id.lstrip("0") or "0"
    if len(significant_digits) > 19:
        raise HTTPException(status_code=400, detail="X-Farm-Id out of range")
    farm_id = int(significant_digits)
    if not 0 < farm_id < 2**62:
        raise HTTPException(status_code=400, detail="X-Farm-Id out of range")
    # Above the int4 PK ceiling no farm can exist — 404, never an asyncpg
    # int32 DataError (500).
    farm = await db.get(Farm, farm_id) if farm_id <= MAX_INT32_ID else None
    # Unknown and forbidden farms share ONE 404 — answering 403 for
    # an existing-but-forbidden id lets any authenticated user enumerate
    # sequential farm ids.
    if farm is None:
        raise HTTPException(status_code=404, detail="Farm not found")

    unsafe_request = request.method not in {"GET", "HEAD", "OPTIONS"}
    scope = getattr(request.state, "authenticated_scope", SessionScope())
    if scope.origin == "PIN" and scope.farm_id != farm.id:
        raise HTTPException(status_code=404, detail="Farm not found")
    if scope.origin == "PIN" and farm.owner_id == user.id:
        raise HTTPException(status_code=403, detail="Farm owners must sign in with their password")
    if farm.owner_id == user.id and scope.origin != "PIN":
        if unsafe_request:
            await _pin_authenticated_user(db, request, user)
            live_farm = (
                await db.execute(
                    select(Farm)
                    .where(Farm.id == farm.id, Farm.owner_id == user.id)
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if live_farm is None:
                raise HTTPException(status_code=404, detail="Farm not found")
            return live_farm
        return farm

    if not unsafe_request:
        membership = await active_membership(db, user.id, farm.id)
        if membership is None or (scope.origin == "PIN" and membership.id != scope.membership_id):
            raise HTTPException(status_code=404, detail="Farm not found")
        # current_membership reuses this instead of re-issuing the identical
        # unlocked SELECT (plus its Role sub-query) for the same request.
        request.state.unlocked_membership = membership
        request.state.unlocked_membership_farm_id = farm.id
        return farm

    # Canonical authorization order for a mutating worker request:
    # Membership SHARE -> authenticated User SHARE -> effective Role SHARE.
    # Owner-initiated reset takes Membership UPDATE -> target User UPDATE, so
    # this order prevents the classic cycle where each transaction holds one
    # row while waiting for the other. The locks remain held until the route's
    # commit/rollback and stale authorization is reloaded after every wait.
    membership = await _lock_membership_row(db, user.id, farm.id)
    if membership is None or (scope.origin == "PIN" and membership.id != scope.membership_id):
        raise HTTPException(status_code=404, detail="Farm not found")
    await _pin_authenticated_user(db, request, user)
    role = await _lock_membership_role(db, membership, farm.id)
    if role is None:
        raise HTTPException(status_code=404, detail="Farm not found")
    membership.role = role
    request.state.locked_membership = membership
    request.state.locked_membership_farm_id = farm.id
    return farm


CurrentFarm = Annotated[Farm, Depends(current_farm)]


async def requested_farm_timezone(request: Request, db: AsyncSession, user: User) -> str | None:
    """The timezone of the farm the request names in ``X-Farm-Id``, when the
    caller may open that farm; None otherwise.

    For a route that needs no farm context (global reference data) but reads
    better in the caller's farm calendar, such as the breed defaults' start
    month (ui-bug-11). It never authorizes anything and never refuses: a
    missing, duplicated, malformed or out-of-range header, an unknown farm and
    another tenant's farm all give None, so the answer cannot tell a caller
    whether someone else's farm exists or where it is. Only the farm's owner
    and its active members (the read path of ``current_farm``) count. Tablet
    (PIN) sessions never reach a farmless route (``current_user`` refuses
    them), and are ignored here all the same.
    """
    values = request.headers.getlist("x-farm-id")
    if len(values) != 1 or not re.fullmatch(r"[0-9]+", values[0]):
        return None
    significant_digits = values[0].lstrip("0") or "0"
    # No farm id above the int4 primary-key ceiling has more than 10 digits.
    if len(significant_digits) > 10:
        return None
    farm_id = int(significant_digits)
    if not 0 < farm_id <= MAX_INT32_ID:
        return None
    if getattr(request.state, "authenticated_scope", SessionScope()).origin == "PIN":
        return None
    farm = await db.get(Farm, farm_id)
    if farm is None:
        return None
    if farm.owner_id != user.id and await active_membership(db, user.id, farm.id) is None:
        return None
    return farm.timezone


async def current_membership(
    request: Request,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
) -> FarmMembership | None:
    """The user's active membership on the current farm; None for the owner.

    Read requests stay lock-free. Unsafe HTTP methods pin the exact active
    membership and permission bundle for the transaction's lifetime.
    """
    if (
        farm.owner_id == user.id
        and getattr(request.state, "authenticated_scope", SessionScope()).origin != "PIN"
    ):
        return None
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        membership = getattr(request.state, "locked_membership", None)
        membership_farm_id = getattr(request.state, "locked_membership_farm_id", None)
        if isinstance(membership, FarmMembership) and membership_farm_id == farm.id:
            return membership
        # Every unsafe CurrentFarm path above either installs the canonical
        # locked bundle or fails. Never fall back to an unlocked authorization
        # read if a future dependency refactor violates that invariant.
        raise _unauthenticated("Authorization could not be pinned")
    cached = getattr(request.state, "unlocked_membership", None)
    cached_farm_id = getattr(request.state, "unlocked_membership_farm_id", None)
    if isinstance(cached, FarmMembership) and cached_farm_id == farm.id:
        return cached
    return await active_membership(db, user.id, farm.id)


CurrentMembership = Annotated[FarmMembership | None, Depends(current_membership)]


def perms_for(user: User, farm: Farm, membership: FarmMembership | None) -> set[str]:
    """Effective permission set: owner → everything; worker → role's bundle."""
    if farm.owner_id == user.id:
        return set(ALL_PERMISSIONS)
    if membership is None or membership.role is None:
        return set()
    return membership.role.permission_set()


async def current_perms(
    request: Request, user: CurrentUser, farm: CurrentFarm, membership: CurrentMembership
) -> set[str]:
    if getattr(request.state, "authenticated_scope", SessionScope()).origin == "PIN":
        return (
            membership.role.permission_set()
            if membership is not None and membership.role is not None
            else set()
        )
    return perms_for(user, farm, membership)


CurrentPerms = Annotated[set[str], Depends(current_perms)]


def require_perm(code: str) -> Callable[..., Awaitable[set[str]]]:
    """Dependency factory: 403 unless the user holds `code` on this farm."""

    async def dependency(
        perms: CurrentPerms, user: CurrentUser, farm: CurrentFarm, db: DbSession
    ) -> set[str]:
        if code not in perms:
            # Denials are attacker-repeatable and can otherwise grow the
            # append-only event table one row (and transaction) per request.
            # Their event-name cardinality is fixed; successful permission or
            # membership mutations retain their durable audit records.
            await db.rollback()
            note_transient_security_signal("rbac.denied")
            raise HTTPException(status_code=403, detail=f"Missing permission: {code}")
        return perms

    return dependency
