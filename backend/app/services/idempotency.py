"""PostgreSQL-backed, transaction-bound HTTP idempotency.

Successful records are retained for ``GOATFARM_IDEMPOTENCY_RETENTION_HOURS``
(seven days by default) so a lost response can be replayed. A scheduled,
fixed-batch ``SKIP LOCKED`` purge bounds retention without making a tenant
request delete a global expiry cohort. Failed/4xx/5xx mutations roll back
their claim and are never replayed.

The records are a replay cache, never a quota (platform-01). A fresh claim
(never a replay) is refused with 429 + Retry-After only when the account has
made more than ``GOATFARM_IDEMPOTENCY_MAX_CLAIMS_PER_ACTOR_PER_WINDOW`` claims
on the farm in the last ``GOATFARM_IDEMPOTENCY_CLAIM_RATE_WINDOW_SECONDS``
(2,000 an hour), or holds more than
``GOATFARM_IDEMPOTENCY_MAX_OPEN_RECORDS_PER_ACTOR`` live records there (a
50,000-row table-size backstop): the write-rate guard that keeps a client
minting fresh keys from outgrowing the purge.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ValidationError
from sqlalchemy import ColumnElement, Select, delete, func, select, true, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .. import metrics
from ..core.config import Settings, get_settings
from ..models import IdempotencyRecord
from ..models.idempotency import CREATE_FARM_IDEMPOTENCY_OPERATION
from ..schemas.common import (
    TOO_MANY_SAVES_REASON,
    ReasonedHTTPException,
    stale_state_conflict,
)
from ..utils import utcnow

MAX_IDEMPOTENCY_KEY_LENGTH = 128
# Password/PIN-bearing operations: keyed HMAC fingerprints only, so a
# database/backup reader cannot test guesses offline.
SENSITIVE_IDEMPOTENCY_OPERATIONS = frozenset(
    {
        "team.workers.create",
        "team.workers.reset-pin",
        # Owner credential rotation: the body carries the chosen password, same offline-guess
        # surface as the other two.
        "team.workers.reset-password",
    }
)

# Printable, non-whitespace ASCII; shared by the header contract and the
# OpenAPI parameter schema published for the required-key routes.
IDEMPOTENCY_KEY_PATTERN = r"^[\x21-\x7e]+$"

# Keep keys opaque but bounded and safe for HTTP/logging infrastructure:
# printable, non-whitespace ASCII. The raw value is hashed before persistence.
_IdempotencyHeader = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=MAX_IDEMPOTENCY_KEY_LENGTH,
        pattern=IDEMPOTENCY_KEY_PATTERN,
    ),
]


def single_idempotency_key(
    request: Request,
    value: _IdempotencyHeader = None,
) -> str | None:
    """Return one unambiguous retry identity.

    ASGI servers and reverse proxies need not choose the same member from
    duplicate request headers. Silently selecting one therefore lets the edge
    and application disagree about which mutation is being deduplicated.
    """
    values = request.headers.getlist("idempotency-key")
    if len(values) > 1:
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key must be supplied exactly once",
        )
    return value


IdempotencyKey = Annotated[str | None, Depends(single_idempotency_key)]


def required_idempotency_key(request: Request, value: _IdempotencyHeader = None) -> str:
    """Same single-header contract as ``single_idempotency_key``, but mandatory.

    For mutations with no database natural key backing them (manual ledger
    rows, feed dispenses) the Idempotency-Key is the only replay defense, so
    a keyless request must be rejected rather than silently committed — a
    non-registry client replaying a lost response would otherwise double-book
    money or double-debit stock.
    """
    key = single_idempotency_key(request, value)
    if key is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "Idempotency-Key header is required for this mutation — "
                "resend the same key to retry safely"
            ),
        )
    return key


RequiredIdempotencyKey = Annotated[str, Depends(required_idempotency_key)]

# A throttled claim's Retry-After (platform-01): never sooner than 30 s, so a
# client that honours it cannot hammer the limit, and never later than an
# hour; a longer wait is simply answered again on the next attempt.
MIN_THROTTLE_RETRY_AFTER_SECONDS = 30
MAX_THROTTLE_RETRY_AFTER_SECONDS = 3600
# The purge-backlog gauge counts expired rows at most this far (an
# index-only range on ix_idempotency_records_expires_at, once per tick).
PURGE_BACKLOG_COUNT_LIMIT = 100_000


async def purge_expired_idempotency_records(
    db: AsyncSession,
    *,
    batch_size: int,
) -> int:
    """Delete at most ``batch_size`` expired rows without cleanup contention."""
    if not 1 <= batch_size <= 10_000:
        raise ValueError("batch_size must be between 1 and 10000")
    now = utcnow()
    candidates = (
        select(IdempotencyRecord.id)
        .where(IdempotencyRecord.expires_at <= now)
        .order_by(IdempotencyRecord.expires_at, IdempotencyRecord.id)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    # Materialize the bounded, locked candidate set before issuing DELETE.
    # PostgreSQL may otherwise re-evaluate a LIMIT subquery while rows are
    # being changed and delete more than ``batch_size`` in one call.
    candidate_ids = list((await db.execute(candidates)).scalars())
    if not candidate_ids:
        return 0
    removed = await db.execute(
        delete(IdempotencyRecord)
        .where(IdempotencyRecord.id.in_(candidate_ids))
        .returning(IdempotencyRecord.id)
    )
    return len(removed.scalars().all())


async def count_expired_idempotency_records(db: AsyncSession, *, limit: int) -> int:
    """Expired rows still awaiting the purge, counted up to ``limit``.

    The bounded count feeds goatfarm_idempotency_purge_backlog after each
    purge tick, so a purge that falls behind the deployment's keyed-write
    rate becomes visible instead of silently growing the table.
    """
    if not 1 <= limit <= 1_000_000:
        raise ValueError("limit must be between 1 and 1000000")
    expired = (
        select(IdempotencyRecord.expires_at)
        .where(IdempotencyRecord.expires_at <= utcnow())
        .limit(limit)
        .subquery("expired")
    )
    return int((await db.execute(select(func.count()).select_from(expired))).scalar_one())


def _claim_scope(farm_id: int | None, actor_id: int) -> tuple[ColumnElement[bool], ...]:
    """One account's claims on one farm (or its farm-less farm creations)."""
    return (
        (
            IdempotencyRecord.farm_id == farm_id
            if farm_id is not None
            else IdempotencyRecord.farm_id.is_(None)
        ),
        IdempotencyRecord.actor_id == actor_id,
    )


def claim_limit_statement(
    *,
    farm_id: int | None,
    actor_id: int,
    checked_at: datetime,
    settings: Settings,
) -> Select[tuple[int, datetime | None, int, datetime | None]]:
    """Both claim limits in one bounded, index-backed query.

    Returns (claims in the window, the oldest of them, live records, the
    soonest of their expiries). Each half reads only this account's newest
    rows on this farm through ix_idempotency_records_actor_created, walking
    it backwards and stopping one row past its limit: a heavy account costs
    at most cap + backstop index entries, never a scan of everything it holds
    or of other tenants' rows. Counted at cap + 1 rows, the window's oldest
    claim is the one whose exit lets the next claim through.

    The live half takes the newest backstop + 1 records and only then keeps
    the unexpired ones (expires_at rides in the index leaf). A record expires
    a fixed retention after it completes, so live records are the newest
    ones; filtering inside the scan would instead invite the planner onto the
    farm-wide ix_idempotency_records_expires_at. Only after the retention is
    shortened can an older record outlive newer ones and fall outside the
    newest backstop + 1; the backstop is a soft table-size bound, and such a
    record still expires on its own schedule.
    """
    scope = _claim_scope(farm_id, actor_id)
    window_start = checked_at - timedelta(seconds=settings.idempotency_claim_rate_window_seconds)
    window_claims = (
        select(IdempotencyRecord.created_at.label("created_at"))
        .where(*scope, IdempotencyRecord.created_at > window_start)
        .order_by(IdempotencyRecord.created_at.desc())
        .limit(settings.idempotency_max_claims_per_actor_per_window + 1)
        .subquery("window_claims")
    )
    newest_records = (
        select(IdempotencyRecord.expires_at.label("expires_at"))
        .where(*scope)
        .order_by(IdempotencyRecord.created_at.desc())
        .limit(settings.idempotency_max_open_records_per_actor + 1)
        .subquery("newest_records")
    )
    claims = (
        select(
            func.count().label("claims"),
            func.min(window_claims.c.created_at).label("oldest_claim_at"),
        )
        .select_from(window_claims)
        .subquery("claims")
    )
    still_live = newest_records.c.expires_at > checked_at
    live = (
        select(
            func.count().filter(still_live).label("live"),
            func.min(newest_records.c.expires_at).filter(still_live).label("soonest_expiry"),
        )
        .select_from(newest_records)
        .subquery("live")
    )
    return select(
        claims.c.claims,
        claims.c.oldest_claim_at,
        live.c.live,
        live.c.soonest_expiry,
    ).select_from(claims.join(live, true()))


def _window_text(seconds: int) -> str:
    if seconds == 3600:
        return "hour"
    if seconds % 3600 == 0:
        return f"{seconds // 3600} hours"
    return f"{math.ceil(seconds / 60)} minutes"


async def _enforce_claim_limits(
    db: AsyncSession,
    settings: Settings,
    *,
    farm_id: int | None,
    actor_id: int,
) -> None:
    """Refuse a fresh claim past either limit with 429 + Retry-After.

    The counts include this (uncommitted, own-transaction) claim, hence the
    strict ``>``. Concurrent claims by the same account can overshoot by the
    concurrency level; both limits are soft. Retry-After is the time until
    the window's oldest counted claim leaves it, or the soonest live record
    expires, clamped to 30-3600 s.
    """
    checked_at = utcnow()
    row = (
        await db.execute(
            claim_limit_statement(
                farm_id=farm_id, actor_id=actor_id, checked_at=checked_at, settings=settings
            )
        )
    ).one()
    claims, oldest_claim_at, live, soonest_expiry = row
    rate_cap = settings.idempotency_max_claims_per_actor_per_window
    backstop = settings.idempotency_max_open_records_per_actor
    waits: list[float] = []
    limit: str | None = None
    if claims > rate_cap and oldest_claim_at is not None:
        window = timedelta(seconds=settings.idempotency_claim_rate_window_seconds)
        waits.append((oldest_claim_at + window - checked_at).total_seconds())
        limit = "rate"
    if live > backstop and soonest_expiry is not None:
        waits.append((soonest_expiry - checked_at).total_seconds())
        limit = "backstop"
    if limit is None:
        return
    retry_after = min(
        max(math.ceil(max(waits)), MIN_THROTTLE_RETRY_AFTER_SECONDS),
        MAX_THROTTLE_RETRY_AFTER_SECONDS,
    )
    minutes = math.ceil(retry_after / 60)
    retry = f"retry in {minutes} minute{'' if minutes == 1 else 's'}"
    if limit == "rate":
        window_text = _window_text(settings.idempotency_claim_rate_window_seconds)
        detail = (
            f"This account made more than {rate_cap} protected saves on this farm in the "
            f"last {window_text}; nothing was saved — {retry}"
        )
    else:
        detail = (
            f"This account holds more than {backstop} protected saves on this farm still "
            f"kept for replay; nothing was saved — {retry}"
        )
    metrics.record_idempotency_throttle_rejection(limit)
    raise ReasonedHTTPException(
        429,
        detail=detail,
        reason=TOO_MANY_SAVES_REASON,
        params={"minutes": minutes},
        headers={"Retry-After": str(retry_after)},
    )


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _canonical_request(
    operation: str,
    payload: BaseModel,
    path_identity: Mapping[str, object],
) -> bytes:
    """Serialize the validated/default-expanded body and path deterministically."""
    return json.dumps(
        {
            "version": 1,
            "operation": operation,
            "path": dict(path_identity),
            "body": payload.model_dump(mode="json", exclude_none=False),
        },
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _request_hashes(
    operation: str,
    payload: BaseModel,
    path_identity: Mapping[str, object],
) -> tuple[str, tuple[str, ...]]:
    """Return the persisted fingerprint and every accepted replay fingerprint.

    Ordinary operations intentionally retain their historical SHA-256
    behavior. Operations whose bodies contain password material use a keyed
    fingerprint so a database/backup reader cannot test password guesses
    offline. Previous keys are verification-only during bounded rotations.
    """
    canonical = _canonical_request(operation, payload, path_identity)
    if operation not in SENSITIVE_IDEMPOTENCY_OPERATIONS:
        request_hash = _sha256(canonical)
        return request_hash, (request_hash,)

    settings = get_settings()
    secrets = (
        settings.idempotency_request_hmac_secret,
        *settings.idempotency_request_hmac_previous_secrets,
    )
    candidates = tuple(
        hmac.new(
            secret.get_secret_value().encode("utf-8"),
            canonical,
            hashlib.sha256,
        ).hexdigest()
        for secret in secrets
    )
    return candidates[0], candidates


def _request_hash_matches(
    operation: str,
    stored_hash: str,
    candidates: tuple[str, ...],
) -> bool:
    if operation not in SENSITIVE_IDEMPOTENCY_OPERATIONS:
        return stored_hash == candidates[0]

    # Evaluate every configured candidate; do not leak which rotation key
    # matched via short-circuit timing.
    matched = 0
    for candidate in candidates:
        matched |= int(hmac.compare_digest(stored_hash, candidate))
    return bool(matched)


async def replay_idempotent_if_committed[ResponseT: BaseModel](
    db: AsyncSession,
    *,
    http_response: Response,
    key: str,
    farm_id: int | None,
    actor_id: int,
    operation: str,
    payload: BaseModel,
    path_identity: Mapping[str, object],
    response_type: type[ResponseT],
) -> ResponseT | None:
    """Read an already-committed result without creating a claim.

    This is a read-only fast path for workflows that must release their
    authorization transaction before expensive off-thread preparation. A
    miss is only a hint: the caller must still use ``execute_idempotent``
    after preparation because another process can commit the same key in the
    meantime. Transaction cleanup deliberately remains the caller's job so it
    can combine this lookup with other cheap read-only preflight checks.
    """
    actor_scoped = farm_id is None
    if actor_scoped != (operation == CREATE_FARM_IDEMPOTENCY_OPERATION):
        raise ValueError(
            "farm_id may be omitted only for the actor-scoped "
            f"{CREATE_FARM_IDEMPOTENCY_OPERATION!r} operation"
        )
    if not 1 <= len(key) <= MAX_IDEMPOTENCY_KEY_LENGTH or any(
        not 0x21 <= ord(char) <= 0x7E for char in key
    ):
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key must be 1-128 printable non-whitespace ASCII characters",
        )

    _current_hash, accepted_request_hashes = _request_hashes(
        operation,
        payload,
        path_identity,
    )
    key_digest = _sha256(key.encode("ascii"))
    existing = (
        await db.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.farm_id == farm_id,
                IdempotencyRecord.actor_id == actor_id,
                IdempotencyRecord.operation == operation,
                IdempotencyRecord.key_digest == key_digest,
            )
        )
    ).scalar_one_or_none()
    # A pool checkout/query can wait behind unrelated work. Retention is
    # evaluated after that await so a record that expires while this replay
    # probe is queued is not returned past its documented boundary.
    if existing is None or existing.expires_at <= utcnow():
        return None
    if not _request_hash_matches(operation, existing.request_hash, accepted_request_hashes):
        raise stale_state_conflict(
            detail="Idempotency-Key was already used with a different request",
        )
    if (
        existing.response_body is None
        or existing.response_status is None
        or existing.completed_at is None
    ):
        raise stale_state_conflict(
            detail="Idempotency result is incomplete; retry with a new key",
        )
    http_response.status_code = existing.response_status
    http_response.headers["Idempotency-Replayed"] = "true"
    return _revalidate_cached_response(response_type, existing.response_body)


def _revalidate_cached_response[ResponseT: BaseModel](
    response_type: type[ResponseT], body: object
) -> ResponseT:
    """Validate a cached response against the current response schema.

    An incompatible stored response is a stale cache: return 409 so the client
    can retry with a new key rather than treating it as a server failure.
    """
    try:
        return response_type.model_validate(body)
    except ValidationError:
        raise stale_state_conflict(
            detail=(
                "This Idempotency-Key recorded a response from an older API "
                "version; retry with a new key"
            ),
        ) from None


async def execute_idempotent[ResponseT: BaseModel](
    db: AsyncSession,
    *,
    http_response: Response,
    key: str | None,
    farm_id: int | None,
    actor_id: int,
    operation: str,
    payload: BaseModel,
    path_identity: Mapping[str, object],
    success_status: int,
    response_type: type[ResponseT],
    mutate: Callable[[], Awaitable[ResponseT]],
) -> ResponseT:
    """Run and commit ``mutate`` once, or replay its committed response.

    PostgreSQL arbitrates simultaneous callers at the unique index. An
    ``ON CONFLICT DO NOTHING`` contender waits for the claimant transaction:
    after a commit it reads/replays that result; after a rollback it acquires
    the claim and performs the mutation itself. This avoids both an aborted
    SQLAlchemy session race and a committed claim without domain side effects.
    """
    actor_scoped = farm_id is None
    if actor_scoped != (operation == CREATE_FARM_IDEMPOTENCY_OPERATION):
        raise ValueError(
            "farm_id may be omitted only for the actor-scoped "
            f"{CREATE_FARM_IDEMPOTENCY_OPERATION!r} operation"
        )
    if key is not None and (
        not 1 <= len(key) <= MAX_IDEMPOTENCY_KEY_LENGTH
        or any(not 0x21 <= ord(char) <= 0x7E for char in key)
    ):
        # The FastAPI header declaration normally rejects this first; retain
        # the invariant here because the service is reusable outside routers.
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key must be 1-128 printable non-whitespace ASCII characters",
        )
    if key is None:
        try:
            response = await mutate()
            await db.commit()
            http_response.status_code = success_status
            return response
        except BaseException:
            await db.rollback()
            raise

    now = utcnow()
    settings = get_settings()
    request_hash, accepted_request_hashes = _request_hashes(operation, payload, path_identity)
    key_digest = _sha256(key.encode("ascii"))
    expires_at = now + timedelta(hours=settings.idempotency_retention_hours)

    try:
        claim = (
            pg_insert(IdempotencyRecord)
            .values(
                farm_id=farm_id,
                actor_id=actor_id,
                operation=operation,
                key_digest=key_digest,
                request_hash=request_hash,
                created_at=now,
                expires_at=expires_at,
            )
            # With no explicit target PostgreSQL arbitrates against either the
            # tenant unique constraint or the NULL-farm partial unique index.
            .on_conflict_do_nothing()
            .returning(IdempotencyRecord.id)
        )
        record_id: int | None = None
        existing: IdempotencyRecord | None = None
        # Two attempts cover a cleanup race or this exact key's bounded expiry
        # removal. No request scans/deletes another tenant's retention cohort.
        for _attempt in range(2):
            record_id = (await db.execute(claim)).scalar_one_or_none()
            if record_id is not None:
                break
            existing = (
                await db.execute(
                    select(IdempotencyRecord).where(
                        IdempotencyRecord.farm_id == farm_id,
                        IdempotencyRecord.actor_id == actor_id,
                        IdempotencyRecord.operation == operation,
                        IdempotencyRecord.key_digest == key_digest,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                continue
            # The conflicting INSERT may have waited behind the claimant,
            # cleanup, or another expiry-boundary takeover. Decide retention
            # against the time the row was actually observed, not the timestamp
            # captured before that wait; otherwise a response that expired while
            # this request was blocked is replayed past its documented boundary.
            if existing.expires_at <= utcnow():
                await db.delete(existing)
                await db.flush()
                existing = None
                continue
            break

        if record_id is None:
            if existing is None:
                raise stale_state_conflict(
                    detail="Idempotency key changed at its expiry boundary; retry",
                )
            if not _request_hash_matches(operation, existing.request_hash, accepted_request_hashes):
                raise stale_state_conflict(
                    detail="Idempotency-Key was already used with a different request",
                )
            if (
                existing.response_body is None
                or existing.response_status is None
                or existing.completed_at is None
            ):
                # Such a row cannot normally be visible: claim and result are
                # committed atomically. Fail closed if manual DB damage exists.
                raise stale_state_conflict(
                    detail="Idempotency result is incomplete; retry with a new key",
                )
            body = existing.response_body
            replay_status = existing.response_status
            await db.rollback()  # read-only replay; release transaction/connection
            http_response.status_code = replay_status
            http_response.headers["Idempotency-Replayed"] = "true"
            return _revalidate_cached_response(response_type, body)

        # Claim limits, checked only on the FRESH-claim path: a replay of an
        # already-committed result is read-only and cannot grow the table, so
        # it stays answerable at any limit (the client's only way to retrieve
        # a committed response it never saw). A refusal comes before any
        # domain mutation runs, and the rollback discards this claim, so the
        # same key saves normally once Retry-After has passed.
        await _enforce_claim_limits(db, settings, farm_id=farm_id, actor_id=actor_id)

        response = await mutate()
        body = response.model_dump(mode="json")
        completed_at = utcnow()
        await db.execute(
            update(IdempotencyRecord)
            .where(IdempotencyRecord.id == record_id)
            .values(
                response_status=success_status,
                response_body=body,
                completed_at=completed_at,
                expires_at=completed_at
                + timedelta(hours=get_settings().idempotency_retention_hours),
            )
        )
        await db.commit()
        http_response.status_code = success_status
        return response
    except BaseException:
        await db.rollback()
        raise
