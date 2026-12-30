"""FastAPI app factory. Dev: uvicorn app.main:app --reload (from backend/)."""

import asyncio
import logging
import math
import os
import re
import signal
import time
import unicodedata
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import RequestResponseEndpoint
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from . import metrics, ratelimit
from .api import (
    animals,
    auth,
    breeding,
    buckets,
    dashboard,
    feeding,
    finance,
    health,
    kidding,
    medicines,
    operational_metrics,
    ops_simulation,
    owner,
    planner,
    purchases,
    quarantine,
    screening,
    simulation,
    tasks,
    team,
    test_results,
)
from .audit import emit_transient_security_signal_summary
from .core.config import Settings, get_settings
from .db import get_engine, get_sessionmaker
from .db_privileges import MissingRuntimePrivilegesError, runtime_privilege_report
from .deps import deactivate_deleted_user_memberships, purge_expired_refresh_sessions
from .models import Farm
from .schemas.common import ERROR_CODES_BY_STATUS, RequestValidationErrorOut
from .schemas.ops import HealthStatusOut, ReadinessStatusOut, ReadinessUnavailableOut
from .security import (
    PasswordWorkCapacityError,
    prime_dummy_password_hash,
    prime_dummy_recovery_code_hash,
    validate_jwt_keypair,
)
from .seed import repair_legacy_data_batch, seed_startup
from .services.animals import skip_inactive_animal_tasks_batch
from .services.cadence import ensure_cadence_farm_batch
from .services.idempotency import (
    IDEMPOTENCY_KEY_PATTERN,
    MAX_IDEMPOTENCY_KEY_LENGTH,
    PURGE_BACKLOG_COUNT_LIMIT,
    count_expired_idempotency_records,
    purge_expired_idempotency_records,
)
from .services.maintenance_progress import MaintenancePage, run_maintenance_page
from .services.notifications.providers import NotificationProvider
from .services.retention import run_retention_sweep
from .services.screening.raw_cleanup import run_raw_cleanup_batch
from .services.screening.s3 import storage_for_settings
from .utils import utcnow

logger = logging.getLogger("goatfarm")

CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]
CORS_HEADERS = [
    "Authorization",
    "Content-Type",
    "Idempotency-Key",
    "X-Farm-Id",
    "X-Request-ID",
]
CORS_EXPOSE_HEADERS = ["Idempotency-Replayed", "X-Request-ID", "Retry-After"]

# Canonical verbs for the bounded metrics method label (RT-M-3); anything
# else collapses to a single "OTHER" series instead of per-spelling series.
_KNOWN_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})

# Mnemonic spellings for the control characters most likely to appear in a
# percent-decoded path; every other control char becomes a \uXXXX escape in
# _log_safe_path (RT-M-4).
_LOG_CONTROL_ESCAPES = {"\r": "\\r", "\n": "\\n", "\t": "\\t"}

# Request ID of the in-flight request, bound into every log record by
# _RequestIdFilter so a user report can be correlated with server logs.
_request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

# Process-local admission controls are safe only while exactly one API process
# owns the deployment. The production API holds this PostgreSQL session lock
# for its complete serving lifetime; a second host/container therefore fails
# startup even when an orchestrator ignores the Compose replica declaration.
_PRODUCTION_API_SINGLETON_LOCK_ID = 718204615
_PRODUCTION_API_SINGLETON_HEARTBEAT_SECONDS = 5
_production_singleton_lease_healthy = True


@dataclass(slots=True)
class _ProductionSingletonLease:
    connection: AsyncConnection
    backend_pid: int


class RequestBodyLimitMiddleware:
    """Bound request bodies both with and without a Content-Length header.

    The receive wrapper counts streamed/chunked bodies before the framework
    concatenates or JSON-decodes them, preventing an unauthenticated client
    from turning an otherwise bounded schema field into process-memory DoS.
    """

    def __init__(self, app: ASGIApp, max_bytes: int, max_target_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.max_target_bytes = max_target_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw_path = scope.get("raw_path") or str(scope.get("path", "")).encode("utf-8")
        query_string = scope.get("query_string", b"")
        if len(raw_path) + (1 if query_string else 0) + len(query_string) > self.max_target_bytes:
            response = JSONResponse(
                status_code=414,
                content={"detail": "Request target is too long"},
            )
            await response(scope, receive, send)
            return

        headers = {name.lower(): value for name, value in scope.get("headers", [])}
        raw_length = headers.get(b"content-length")
        if raw_length is not None:
            try:
                content_length = int(raw_length)
            except ValueError:
                response = JSONResponse(
                    status_code=400, content={"detail": "Invalid Content-Length"}
                )
                await response(scope, receive, send)
                return
            if content_length < 0:
                response = JSONResponse(
                    status_code=400, content={"detail": "Invalid Content-Length"}
                )
                await response(scope, receive, send)
                return
            if content_length > self.max_bytes:
                response = JSONResponse(
                    status_code=413,
                    content={"detail": "Request body is too large"},
                )
                await response(scope, receive, send)
                return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    # Raised while the request is parsed inside FastAPI's
                    # exception boundary, producing the normal JSON 413.
                    raise HTTPException(status_code=413, detail="Request body is too large")
            return message

        await self.app(scope, limited_receive, send)


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _request_id_var.get()
        return True


def _configure_logging() -> None:
    """Add request IDs while respecting operator and test logging configuration.

    Install an INFO handler only when no handlers exist. Existing handlers
    retain their levels and receive the request-ID filter.
    """
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s",
        )
    for handler in root.handlers:
        if not any(isinstance(f, _RequestIdFilter) for f in handler.filters):
            handler.addFilter(_RequestIdFilter())


async def _acquire_production_singleton_lease(
    settings: Settings,
) -> _ProductionSingletonLease | None:
    """Hold the deployment-wide API singleton lease, or fail closed.

    PostgreSQL advisory locks are scoped to one physical session. A dedicated
    pooled connection remains checked out until shutdown so normal request
    transaction boundaries cannot release or inherit the lease.
    """
    if settings.environment != "production":
        return None
    connection = await get_engine().connect()
    try:
        acquired = await connection.scalar(
            text("SELECT pg_try_advisory_lock(:lock_id)"),
            {"lock_id": _PRODUCTION_API_SINGLETON_LOCK_ID},
        )
        if acquired is not True:
            raise RuntimeError(
                "Refusing to boot: another production API replica owns the "
                "deployment singleton lease. Process-local admission controls "
                "require exactly one API replica."
            )
        backend_pid = await connection.scalar(text("SELECT pg_backend_pid()"))
        if not isinstance(backend_pid, int):
            raise RuntimeError("Could not identify the singleton lease database session")
        # End SQLAlchemy's implicit transaction; the session lock deliberately
        # survives the commit and the connection stays checked out below.
        await connection.commit()
    except Exception:
        await connection.close()
        raise
    logger.info("acquired production API singleton lease")
    global _production_singleton_lease_healthy
    _production_singleton_lease_healthy = True
    return _ProductionSingletonLease(connection=connection, backend_pid=backend_pid)


async def _release_production_singleton_lease(
    lease: _ProductionSingletonLease | None,
) -> None:
    if lease is None:
        return
    connection = lease.connection
    try:
        released = await connection.scalar(
            text("SELECT pg_advisory_unlock(:lock_id)"),
            {"lock_id": _PRODUCTION_API_SINGLETON_LOCK_ID},
        )
        await connection.commit()
        if released is not True:
            logger.error("production API singleton lease was not owned at shutdown")
    finally:
        await connection.close()


async def _verify_api_database_privileges() -> None:
    """Refuse to serve when the API's own login lacks its manifest (ops-01)."""
    async with get_engine().connect() as connection:
        report = await connection.run_sync(
            lambda sync_connection: runtime_privilege_report(sync_connection, "api")
        )
    report.raise_if_incomplete()


def _terminate_after_singleton_lease_loss() -> None:
    """Ask the ASGI server to stop after the fail-closed flag is visible."""
    os.kill(os.getpid(), signal.SIGTERM)


async def _production_singleton_lease_watchdog(
    lease: _ProductionSingletonLease | None,
    interval_seconds: float = _PRODUCTION_API_SINGLETON_HEARTBEAT_SECONDS,
) -> None:
    """Continuously prove that the original PostgreSQL session owns the lock.

    A checked-out SQLAlchemy connection can reconnect after an idle network or
    proxy failure. Comparing the backend PID as well as `pg_locks` prevents a
    replacement session from silently masquerading as the original lease.
    """
    if lease is None:
        return
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            held = await lease.connection.scalar(
                text(
                    "SELECT pg_backend_pid() = :backend_pid "
                    "AND EXISTS ("
                    "SELECT 1 FROM pg_locks "
                    "WHERE locktype = 'advisory' "
                    "AND pid = pg_backend_pid() "
                    "AND classid = 0 "
                    "AND objid = :lock_id "
                    "AND objsubid = 1 "
                    "AND granted"
                    ")"
                ),
                {
                    "backend_pid": lease.backend_pid,
                    "lock_id": _PRODUCTION_API_SINGLETON_LOCK_ID,
                },
            )
            await lease.connection.commit()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.critical(
                "production API singleton lease heartbeat failed; terminating",
                exc_info=True,
            )
            held = False
        if held is True:
            continue
        global _production_singleton_lease_healthy
        _production_singleton_lease_healthy = False
        logger.critical("production API singleton lease was lost; terminating")
        _terminate_after_singleton_lease_loss()
        return


async def _throttle_summary_loop(interval_seconds: int = 300) -> None:
    """Periodically log bounded authentication-failure aggregates.

    A slow distributed campaign is visible here even when it never dominates
    an individual request stream; in-memory state also dies with the process.
    One summary line per scope/signal and interval keeps evidence greppable
    without allowing attacker-controlled credentials to amplify log writes."""
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            summary = ratelimit.drain_throttle_rejections()
            if summary:
                logger.info(
                    "auth rate-limit 429 summary (last %ss): %s",
                    interval_seconds,
                    ", ".join(f"{scope}={count}" for scope, count in sorted(summary.items())),
                )
            emit_transient_security_signal_summary(interval_seconds)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("throttle summary loop iteration failed")


async def _refresh_session_cleanup_loop(
    interval_seconds: int,
    batch_size: int,
    max_batches: int,
) -> None:
    """Bound refresh-session retention for a process that runs indefinitely."""
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            removed_total = 0
            for _batch in range(max_batches):
                async with get_sessionmaker()() as db:
                    removed = await purge_expired_refresh_sessions(
                        db,
                        batch_size=batch_size,
                    )
                    await db.commit()
                metrics.record_refresh_session_purge_batch(removed)
                removed_total += removed
                if removed < batch_size:
                    break
            if removed_total:
                logger.info("purged %d expired refresh_sessions rows", removed_total)
        except asyncio.CancelledError:
            raise
        except Exception:
            # A transient database outage must not kill the maintenance loop;
            # readiness reports the outage and the next interval retries.
            logger.exception("periodic refresh-session cleanup failed")


async def _idempotency_cleanup_loop(
    interval_seconds: int,
    batch_size: int,
    max_batches: int,
) -> None:
    """Purge finite expiry batches outside all user request transactions.

    After each tick the expired rows still waiting are counted (bounded) into
    goatfarm_idempotency_purge_backlog, so a purge that falls behind the
    deployment's keyed-write rate is visible (platform-01).
    """
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            removed_total = 0
            for _batch in range(max_batches):
                async with get_sessionmaker()() as db:
                    removed = await purge_expired_idempotency_records(db, batch_size=batch_size)
                    await db.commit()
                metrics.record_maintenance_batch("idempotency_purge", removed)
                removed_total += removed
                if removed < batch_size:
                    break
            if removed_total:
                logger.info("purged %d expired idempotency records", removed_total)
            async with get_sessionmaker()() as db:
                backlog = await count_expired_idempotency_records(
                    db, limit=PURGE_BACKLOG_COUNT_LIMIT
                )
            metrics.set_idempotency_purge_backlog(backlog)
            if backlog >= batch_size * max_batches:
                logger.warning(
                    "idempotency purge is behind: %d%s expired records remain after a "
                    "full tick; raise GOATFARM_IDEMPOTENCY_CLEANUP_MAX_BATCHES or "
                    "BATCH_SIZE, or shorten the INTERVAL",
                    backlog,
                    "+" if backlog >= PURGE_BACKLOG_COUNT_LIMIT else "",
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("periodic idempotency cleanup failed")


async def _screening_raw_cleanup_loop(
    interval_seconds: int,
    batch_size: int,
    max_batches: int,
) -> None:
    """Permanently purge raw uploads after every presigned write window.

    The first finite pass runs immediately so a restart resumes expired
    obligations without adding another interval of exposure.  Each batch's
    service call commits its claim before S3 I/O and opens fresh transactions
    for outcome acknowledgement; this loop never holds a database connection
    while waiting on object storage.
    """
    first = True
    while True:
        if not first:
            await asyncio.sleep(interval_seconds)
        first = False
        try:
            claimed_total = 0
            completed_total = 0
            in_progress_total = 0
            failed_total = 0
            acknowledgement_failed_total = 0
            settings = get_settings()
            storage = storage_for_settings(settings)
            for _batch in range(max_batches):
                summary = await run_raw_cleanup_batch(
                    get_sessionmaker(),
                    storage,
                    batch_size=batch_size,
                    # screening-01: while a worker can still ingest an upload,
                    # its purge waits; with screening off it runs as before.
                    postpone_awaiting_ingest=settings.screening_enabled,
                )
                claimed_total += summary.claimed
                completed_total += summary.completed
                in_progress_total += summary.in_progress
                failed_total += summary.failed
                acknowledgement_failed_total += summary.acknowledgement_failed
                metrics.record_maintenance_batch("screening_raw_cleanup", summary.completed)
                if summary.claimed < batch_size:
                    break
            if claimed_total:
                logger.info(
                    "raw screening cleanup claimed=%d completed=%d in_progress=%d failed=%d "
                    "acknowledgement_failed=%d",
                    claimed_total,
                    completed_total,
                    in_progress_total,
                    failed_total,
                    acknowledgement_failed_total,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("periodic raw screening cleanup failed")


async def _legacy_data_repair_loop(
    interval_seconds: int,
    farm_batch_size: int,
    task_batch_size: int,
    max_batches: int,
) -> None:
    """Repair legacy tenants after readiness, in finite concurrent-safe units."""
    while True:
        try:
            repaired_farms = 0
            repaired_tasks = 0
            for _batch in range(max_batches):
                async with get_sessionmaker()() as db:
                    farms, tasks_count = await repair_legacy_data_batch(
                        db,
                        farm_batch_size=farm_batch_size,
                        task_batch_size=task_batch_size,
                    )
                    await db.commit()
                repaired_farms += farms
                repaired_tasks += tasks_count
                metrics.record_maintenance_batch("legacy_repair", farms + tasks_count)
                if farms < farm_batch_size and tasks_count < task_batch_size:
                    break
            if repaired_farms or repaired_tasks:
                logger.info(
                    "legacy repair processed farms=%d tasks=%d",
                    repaired_farms,
                    repaired_tasks,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("periodic legacy-data repair failed")
        await asyncio.sleep(interval_seconds)


async def _inactive_animal_task_cleanup_loop(
    interval_seconds: int,
    batch_size: int,
    max_batches: int,
) -> None:
    """Converge hidden duties after animal lifecycle exits in finite units."""
    while True:
        try:
            removed_total = 0
            for _batch in range(max_batches):
                async with get_sessionmaker()() as db:
                    removed = await skip_inactive_animal_tasks_batch(
                        db,
                        batch_size=batch_size,
                    )
                    await db.commit()
                metrics.record_maintenance_batch("inactive_animal_tasks", removed)
                removed_total += removed
                if removed < batch_size:
                    break
            if removed_total:
                logger.info(
                    "skipped %d pending tasks linked to inactive animals",
                    removed_total,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("periodic inactive-animal task cleanup failed")
        await asyncio.sleep(interval_seconds)


async def _deleted_membership_cleanup_loop(
    interval_seconds: int,
    batch_size: int,
    max_batches: int,
) -> None:
    """Converge retained memberships after authoritative User tombstones."""
    while True:
        try:
            deactivated_total = 0
            for _batch in range(max_batches):
                async with get_sessionmaker()() as db:
                    deactivated = await deactivate_deleted_user_memberships(
                        db,
                        batch_size=batch_size,
                    )
                    await db.commit()
                metrics.record_maintenance_batch("deleted_memberships", deactivated)
                deactivated_total += deactivated
                if deactivated < batch_size:
                    break
            if deactivated_total:
                logger.info(
                    "deactivated %d memberships retained for deleted users",
                    deactivated_total,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("periodic deleted-membership cleanup failed")
        await asyncio.sleep(interval_seconds)


async def _retention_sweep_loop() -> None:
    """Daily data-retention sweep.

    Aged screening fact chains, operational ledgers, empty batch anchors, and
    long-terminal duties grow without bound otherwise. Development can disable
    the loop explicitly; production refuses that unsafe configuration. The sweep
    itself commits per farm, so one interval's work is a series of small
    tenant transactions, never one unbounded delete. The FIRST sweep runs
    immediately on startup — enabling the feature is the operator asking for
    a cleanup now, not after a full interval — and each
    pass opens its own session, so no pooled connection is held across the
    whole multi-farm sweep.
    """
    settings = get_settings()
    if not settings.retention_sweep_enabled:
        return
    first = True
    after_farm_id = 0
    while True:
        if not first:
            await asyncio.sleep(settings.retention_sweep_interval_seconds)
        first = False
        try:
            async with get_sessionmaker()() as db:
                summary = await run_retention_sweep(db, settings, after_farm_id=after_farm_id)
                await db.commit()
            after_farm_id = 0 if summary.exhausted else summary.last_farm_id
            metrics.record_maintenance_batch("retention_sweep", summary.total_deleted)
            if summary.failed_farms:
                logger.error(
                    "retention sweep skipped failed_farms=%d (per-farm errors above)",
                    summary.failed_farms,
                )
            if summary.total_progress:
                logger.info(
                    "retention sweep deleted findings=%d runs=%d crops=%d claims=%d "
                    "images=%d batches=%d call_reservations=%d daily_budgets=%d "
                    "notification_log=%d notification_outbox=%d terminal_tasks=%d "
                    "deletion_intents_staged=%d object_deletions_verified=%d "
                    "deletion_intents_requeued=%d",
                    summary.screening_findings,
                    summary.screening_runs,
                    summary.screening_crops,
                    summary.screening_content_claims,
                    summary.screening_images,
                    summary.screening_batches,
                    summary.screening_call_reservations,
                    summary.screening_daily_budgets,
                    summary.notification_log,
                    summary.notification_outbox,
                    summary.terminal_tasks,
                    summary.screening_deletion_intents_staged,
                    summary.screening_object_deletions_verified,
                    summary.screening_deletion_intents_requeued,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            # A transient database outage must not kill the maintenance loop;
            # readiness reports the outage and the next interval retries.
            logger.exception("periodic retention sweep failed")


async def _notification_alert_farm_batch(
    settings: Settings, provider: NotificationProvider, after_farm_id: int
) -> tuple[int, int, bool]:
    """One ordered farm page; each tenant's commits and rollback are isolated."""
    from sqlalchemy import select

    from .services.notifications import (
        feed_reorder_daily,
        kidding_watch_daily,
        overdue_critical_sweep,
    )

    async with get_sessionmaker()() as db:
        ids = list(
            (
                await db.execute(
                    select(Farm.id)
                    .where(Farm.id > after_farm_id)
                    .order_by(Farm.id)
                    .limit(settings.notifications_loop_batch_size + 1)
                )
            ).scalars()
        )
    page = ids[: settings.notifications_loop_batch_size]
    slots = asyncio.BoundedSemaphore(settings.notifications_delivery_concurrency)

    async def run_farm(farm_id: int) -> None:
        try:
            async with slots, get_sessionmaker()() as db:
                farm = await db.get(Farm, farm_id)
                if farm is None:
                    return
                await overdue_critical_sweep(db, settings, provider, farm)
                await kidding_watch_daily(db, settings, provider, farm)
                await feed_reorder_daily(db, settings, provider, farm)
        except Exception:
            logger.exception("hourly notification alerts failed for farm %s", farm_id)

    await asyncio.gather(*(run_farm(farm_id) for farm_id in page))
    return (
        len(page),
        page[-1] if page else after_farm_id,
        len(ids) <= settings.notifications_loop_batch_size,
    )


async def _notification_alert_maintenance_page(
    settings: Settings, provider: NotificationProvider, sweep_hour: datetime
) -> MaintenancePage | None:
    async def alert_page(after_farm_id: int) -> MaintenancePage:
        processed, cursor, exhausted = await _notification_alert_farm_batch(
            settings, provider, after_farm_id
        )
        return MaintenancePage(processed, cursor, exhausted)

    async with get_sessionmaker()() as checkpoint_db:
        return await run_maintenance_page(
            checkpoint_db, "notification_alerts", alert_page, sweep_hour=sweep_hour
        )


async def _notification_outbox_loop(settings: Settings, provider: NotificationProvider) -> None:
    from .services.notifications.outbox import dispatch_pending_alerts

    while True:
        try:
            await dispatch_pending_alerts(settings, provider)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("notification outbox iteration failed")
        await asyncio.sleep(60)


async def _notification_digest_loop(settings: Settings, provider: NotificationProvider) -> None:
    from .services.notifications import farms_ready_for_digest, run_digest_for_farm

    while True:
        try:
            now = utcnow().replace(tzinfo=UTC)
            async with get_sessionmaker()() as db:
                digest_ids = [farm.id for farm in await farms_ready_for_digest(db, settings, now)]
            slots = asyncio.BoundedSemaphore(settings.notifications_delivery_concurrency)

            async def run_farm(farm_id: int, farm_slots: asyncio.BoundedSemaphore = slots) -> None:
                try:
                    async with farm_slots, get_sessionmaker()() as db:
                        farm = await db.get(Farm, farm_id)
                        if farm is None:
                            return
                        summary = await run_digest_for_farm(db, settings, provider, farm)
                        if summary.sent or summary.skipped:
                            logger.info(
                                "digest farm=%s sent=%d skipped=%d",
                                farm_id,
                                summary.sent,
                                summary.skipped,
                            )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("notification digest failed for farm %s", farm_id)

            await asyncio.gather(*(run_farm(farm_id) for farm_id in digest_ids))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("notification digest iteration failed")
        await asyncio.sleep(60)


async def _notification_periodic_alert_loop(
    settings: Settings, provider: NotificationProvider
) -> None:
    while True:
        try:
            now = utcnow().replace(tzinfo=UTC)
            sweep_hour = now.replace(minute=0, second=0, microsecond=0)
            page = await _notification_alert_maintenance_page(settings, provider, sweep_hour)
            if page is not None:
                metrics.record_maintenance_batch("notification_alerts", page.processed)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("periodic notification alert iteration failed")
        await asyncio.sleep(60)


async def _notifications_loop() -> None:
    """Independently scheduled notification classes with shared admission.

    A slow outbox recipient cannot delay a digest or the periodic alert
    checkpoint. Provider I/O is bounded globally and per farm by the delivery
    service. Disabled deployments exit immediately.
    """
    settings = get_settings()
    if not settings.notifications_enabled:
        return
    from .services.notifications import build_notification_provider

    provider = None
    try:
        while provider is None:
            await asyncio.sleep(60)
            try:
                provider = build_notification_provider(settings)
            except Exception:
                logger.exception("notification provider build failed; retrying next tick")
        await asyncio.gather(
            _notification_outbox_loop(settings, provider),
            _notification_digest_loop(settings, provider),
            _notification_periodic_alert_loop(settings, provider),
        )
    finally:
        # Close the provider's owned httpx transport on shutdown, mirroring
        # the screening worker. Test doubles without transports are skipped.
        aclose = getattr(provider, "aclose", None)
        if aclose is not None:
            with suppress(Exception):
                await aclose()


async def _cadence_materialization_loop(
    interval_seconds: int,
    farm_batch_size: int,
    max_batches: int,
) -> None:
    """Materialize recurring husbandry duties for every farm, in keyset pages.

    The task board GET is read-only; this short-interval sweep is what brings
    each farm's cadence calendar onto the board. Pages are finite and keyset
    (id > cursor), and the per-farm advisory lock inside the cadence service
    serializes any overlap between two sweeps of a rolling deploy. A separate
    durable checkpoint transaction excludes simultaneous schedulers and
    advances only after one whole page finishes; restarts resume that cursor.
    """

    async def cadence_page(after_farm_id: int) -> MaintenancePage:
        # The cadence service commits each farm independently. Its session
        # must never own the page checkpoint lock.
        async with get_sessionmaker()() as db:
            processed, cursor = await ensure_cadence_farm_batch(
                db,
                batch_size=farm_batch_size,
                after_farm_id=after_farm_id,
            )
            await db.commit()
        return MaintenancePage(processed, cursor, processed < farm_batch_size)

    while True:
        await asyncio.sleep(interval_seconds)
        try:
            processed_total = 0
            for _batch in range(max_batches):
                async with get_sessionmaker()() as checkpoint_db:
                    page = await run_maintenance_page(checkpoint_db, "cadence", cadence_page)
                if page is None:
                    break
                metrics.record_maintenance_batch("cadence_materialization", page.processed)
                processed_total += page.processed
                if page.exhausted:
                    break
            if processed_total:
                logger.info("cadence sweep materialized duties for %d farms", processed_total)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("periodic cadence materialization failed")


def _enforce_production_private_key_mode() -> None:
    """RT-A-3: refuse to boot when the production private key is shared.

    A world-readable mounted private key boots cleanly through
    ``validate_jwt_keypair`` but hands the RS256 signing capability to every
    local account on the host. ``os.stat`` follows the K8s-secret symlink
    deliberately kept legal for key reads; the pinned-fd in-read replacement
    check in security.py covers swap-in races. No-op outside production.
    """
    if get_settings().environment != "production":
        return
    private_key_path = Path(get_settings().jwt_private_key_path)
    key_mode = private_key_path.stat().st_mode
    if key_mode & 0o077:
        raise RuntimeError(
            f"Refusing to boot: JWT private key {private_key_path} is "
            f"group/other accessible (mode {oct(key_mode & 0o777)}) — "
            "chmod 600 it (mount secrets with restricted permissions)"
        )


def _metrics_method(request: Request) -> str:
    """Canonical verb for the metrics label (RT-M-3).

    The raw method token is attacker-chosen; free-range values give the
    label unbounded cardinality (one Prometheus time series per spelling).
    Map anything outside the standard verbs to a single OTHER bucket.
    """
    return request.method if request.method in _KNOWN_HTTP_METHODS else "OTHER"


def _log_safe_path(path: str) -> str:
    """Single-line, control-free path for request logs (RT-M-4).

    The logged path is percent-decoded upstream, so %0A/%0D inject
    newlines into the log line. Escape every control character (C0, DEL,
    C1) plus the Unicode line/paragraph separators so one request cannot
    forge subsequent log records or smuggle terminal escapes into log
    viewers. \r/\n/\t keep mnemonic spellings for grep-friendliness.
    """
    return "".join(
        _LOG_CONTROL_ESCAPES.get(char, f"\\u{ord(char):04x}")
        if unicodedata.category(char) == "Cc" or char in "\u2028\u2029"
        else char
        for char in path
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    # Schema is owned by Alembic (alembic upgrade head). Before readiness we
    # seed only fixed-size global reference data; tenant role/inventory/task
    # repair is the finite post-readiness worker below.
    settings = get_settings()
    logger.info("startup (environment=%s)", settings.environment)
    # Single-process guard: the auth rate limiter, simulation CPU budget and
    # worker-idempotency gates are in-memory per-process controls that the
    # provided Dockerfile's `--workers 1` makes correct. Any other launcher
    # (bare uvicorn --workers N, replicas) silently multiplies every budget
    # — surface that loudly instead of mis-deploying quietly. Detecting the
    # actual worker count is not reliably possible from inside the process.
    workers_env = os.environ.get("UVICORN_WORKERS", "1")
    concurrency_env = os.environ.get("WEB_CONCURRENCY", "1")
    if workers_env != "1" or concurrency_env != "1":
        logger.warning(
            "UVICORN_WORKERS/WEB_CONCURRENCY indicates a multi-process deployment: "
            "auth throttles, the simulation CPU budget and worker idempotency gates "
            "are per-process and will be multiplied. The provided Dockerfile runs "
            "--workers 1 by design."
        )
    # Fail before accepting traffic when active/previous production key files
    # are missing, malformed, weak, duplicate, unreadable, or when the active
    # pair does not match. Development may generate its active pair here.
    validate_jwt_keypair()
    _enforce_production_private_key_mode()
    # Without trusted proxy configuration, all forwarded clients share the
    # proxy's rate-limit identity. Warn operators to configure every proxy hop.
    if settings.environment == "production" and not settings.trusted_proxy_hosts:
        logger.warning(
            "GOATFARM_TRUSTED_PROXY_HOSTS is empty in production: X-Forwarded-For "
            "is ignored and every client shares one rate-limit identity. If any "
            "proxy, load balancer, or TLS terminator fronts this process, add "
            "its IP to GOATFARM_TRUSTED_PROXY_HOSTS or the per-IP auth ledgers "
            "become deployment-wide (one attacker locks out all signups)."
        )
    # Warm the timing-equalization dummy hashes so the first unknown-email
    # login, and the first recovery-code check with no unused code left, pay
    # no cold-start cost (the recovery one is at the recovery-code profile).
    prime_dummy_password_hash()
    prime_dummy_recovery_code_hash()
    singleton_connection = await _acquire_production_singleton_lease(settings)
    try:
        # ops-01: fail closed before writing anything when this login lacks a
        # table or sequence privilege the release needs (or the database is
        # not migrated to it), naming each one and the fix, instead of
        # answering 500 to the first request that touches it.
        await _verify_api_database_privileges()
        async with get_sessionmaker()() as db:
            await seed_startup(db)
            # One finite boot batch bounds readiness latency; the periodic
            # worker continues any remaining expiry cleanup after readiness.
            removed = await purge_expired_refresh_sessions(
                db,
                batch_size=get_settings().refresh_session_cleanup_batch_size,
            )
            if removed:
                logger.info("purged %d expired refresh_sessions rows", removed)
            await db.commit()
    except MissingRuntimePrivilegesError as exc:
        logger.critical("%s", exc)
        await _release_production_singleton_lease(singleton_connection)
        raise
    except Exception:
        logger.critical("startup seeding failed; refusing to serve", exc_info=True)
        await _release_production_singleton_lease(singleton_connection)
        raise
    refresh_cleanup_task = asyncio.create_task(
        _refresh_session_cleanup_loop(
            get_settings().refresh_session_cleanup_interval_seconds,
            get_settings().refresh_session_cleanup_batch_size,
            get_settings().refresh_session_cleanup_max_batches,
        ),
        name="refresh-session-cleanup",
    )
    idempotency_cleanup_task = asyncio.create_task(
        _idempotency_cleanup_loop(
            get_settings().idempotency_cleanup_interval_seconds,
            get_settings().idempotency_cleanup_batch_size,
            get_settings().idempotency_cleanup_max_batches,
        ),
        name="idempotency-cleanup",
    )
    screening_raw_cleanup_task = asyncio.create_task(
        _screening_raw_cleanup_loop(
            get_settings().screening_raw_cleanup_interval_seconds,
            get_settings().screening_raw_cleanup_batch_size,
            get_settings().screening_raw_cleanup_max_batches,
        ),
        name="screening-raw-cleanup",
    )
    legacy_repair_task = asyncio.create_task(
        _legacy_data_repair_loop(
            get_settings().legacy_repair_interval_seconds,
            get_settings().legacy_repair_farm_batch_size,
            get_settings().legacy_repair_task_batch_size,
            get_settings().legacy_repair_max_batches,
        ),
        name="legacy-data-repair",
    )
    inactive_animal_task_cleanup_task = asyncio.create_task(
        _inactive_animal_task_cleanup_loop(
            get_settings().inactive_animal_task_cleanup_interval_seconds,
            get_settings().inactive_animal_task_cleanup_batch_size,
            get_settings().inactive_animal_task_cleanup_max_batches,
        ),
        name="inactive-animal-task-cleanup",
    )
    deleted_membership_cleanup_task = asyncio.create_task(
        _deleted_membership_cleanup_loop(
            get_settings().deleted_membership_cleanup_interval_seconds,
            get_settings().deleted_membership_cleanup_batch_size,
            get_settings().deleted_membership_cleanup_max_batches,
        ),
        name="deleted-membership-cleanup",
    )
    retention_sweep_task = asyncio.create_task(_retention_sweep_loop(), name="retention-sweep")
    notifications_task = asyncio.create_task(_notifications_loop(), name="notifications")
    cadence_materialization_task = asyncio.create_task(
        _cadence_materialization_loop(
            get_settings().cadence_materialization_interval_seconds,
            get_settings().cadence_materialization_farm_batch_size,
            get_settings().cadence_materialization_max_batches,
        ),
        name="cadence-materialization",
    )
    throttle_summary_task = asyncio.create_task(_throttle_summary_loop(), name="throttle-summary")
    singleton_lease_watchdog_task = asyncio.create_task(
        _production_singleton_lease_watchdog(singleton_connection),
        name="production-singleton-lease-watchdog",
    )
    try:
        yield
    finally:
        refresh_cleanup_task.cancel()
        notifications_task.cancel()
        idempotency_cleanup_task.cancel()
        screening_raw_cleanup_task.cancel()
        throttle_summary_task.cancel()
        legacy_repair_task.cancel()
        inactive_animal_task_cleanup_task.cancel()
        deleted_membership_cleanup_task.cancel()
        cadence_materialization_task.cancel()
        retention_sweep_task.cancel()
        singleton_lease_watchdog_task.cancel()
        for cleanup_task in (
            refresh_cleanup_task,
            notifications_task,
            idempotency_cleanup_task,
            screening_raw_cleanup_task,
            legacy_repair_task,
            inactive_animal_task_cleanup_task,
            deleted_membership_cleanup_task,
            cadence_materialization_task,
            retention_sweep_task,
            throttle_summary_task,
            singleton_lease_watchdog_task,
        ):
            with suppress(asyncio.CancelledError):
                await cleanup_task
        logger.info("shutdown: disposing database engine")
        await _release_production_singleton_lease(singleton_connection)
        await get_engine().dispose()


def _json_safe(value: Any) -> Any:
    """Make a validation-error payload JSON-safe. Starlette's JSONResponse
    dumps with allow_nan=False, so a rejected non-finite float (raw JSON
    `NaN`/`Infinity` hitting a FiniteFloat validator) would otherwise crash
    the 422 response itself and surface as a 500."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)  # "nan" / "inf" / "-inf"
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


async def request_validation_handler(_request: Request, exc: Exception) -> JSONResponse:
    """Return a stable 422 without reflecting rejected request data.

    Pydantic's raw errors include an ``input`` member.  Echoing it can place a
    mistyped password, clinical note, or other sensitive value into browser
    tooling and intermediary diagnostics.  Clients only need the location,
    machine type, and message; those fields are also safe from non-finite JSON
    values that motivated the original sanitizer.
    """
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    public_errors = [
        {key: error[key] for key in ("type", "loc", "msg") if key in error} for error in errors
    ]
    return JSONResponse(
        status_code=422,
        content={
            "detail": _json_safe(jsonable_encoder(public_errors)),
            "code": ERROR_CODES_BY_STATUS[422],
        },
    )


async def http_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    """Preserve HTTPException details and headers while adding a stable code.

    Localized clients use codes rather than parsing English details. Conflict
    codes distinguish lifecycle conflicts, standing quotas, and stale state
    even though each uses HTTP 409.
    """
    status_code = getattr(exc, "status_code", 500)
    content: dict[str, Any] = {"detail": getattr(exc, "detail", None)}
    conflict_code = getattr(exc, "conflict_code", None)
    # ui-bug-09: a switched-off feature's 404 names itself (FEATURE_DISABLED,
    # schemas.common.FeatureDisabledHTTPException); every other 404 stays code-less.
    error_code = getattr(exc, "error_code", None)
    code = (
        conflict_code
        if isinstance(conflict_code, str)
        else error_code
        if isinstance(error_code, str)
        else ERROR_CODES_BY_STATUS.get(status_code)
    )
    if code is not None:
        content["code"] = code
    # frontend-02: the refusal's reason and its parameters (RFC 9457
    # extension members, schemas.common.ReasonedHTTPException). Only a
    # refusal that names one sends them, so every other body is unchanged.
    reason = getattr(exc, "reason", None)
    if isinstance(reason, str) and reason:
        content["reason"] = reason
        params = getattr(exc, "params", None)
        if isinstance(params, dict) and params:
            content["params"] = params
    headers = getattr(exc, "headers", None)
    return JSONResponse(status_code=status_code, content=content, headers=headers)


def _apply_baseline_response_headers(request: Request, response: Response, request_id: str) -> None:
    """Correlation + baseline browser protections for every response.

    API deployments are sometimes exposed directly rather than solely through
    the hardened Next.js server, so these are set at this boundary too.
    """
    response.headers["X-Request-ID"] = request_id
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.url.path.startswith("/api/"):
        # Auth and farm payloads contain private data and bearer-adjacent
        # state. Shared browsers/proxies must not retain API responses.
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Log the traceback (with request ID) but return an opaque 500 — no
    internals leak to the client.

    Starlette routes the ``Exception`` key to ServerErrorMiddleware, the
    OUTERMOST wrapper, so this runs above request_id_middleware: its `finally`
    has already reset the contextvar (the traceback would be logged as `[-]`)
    and its header pass never sees this response. Recover the id the middleware
    stashed on the request and stamp the same headers here instead. The
    exception is still re-raised by ServerErrorMiddleware afterwards, so the
    ASGI server keeps its own error signal.
    """
    request_id = getattr(request.state, "request_id", None) or _request_id_var.get()
    token = _request_id_var.set(request_id)
    try:
        # The percent-decoded path carries the same %0A/%0D log-forgery
        # surface as the access log (RT-M-4) — sanitize here too, or a 500 on
        # a crafted path can forge subsequent log records from this sink.
        logger.error(
            "unhandled error on %s %s",
            request.method,
            _log_safe_path(request.url.path),
            exc_info=exc,
        )
    finally:
        _request_id_var.reset(token)
    response = JSONResponse(status_code=500, content={"detail": "Internal server error"})
    _apply_baseline_response_headers(request, response, request_id)
    # ``Exception`` is rendered by Starlette's outer ServerErrorMiddleware,
    # above every user-installed middleware.  CORSMiddleware therefore never
    # sees this response; reproduce its exact-origin simple-response headers so
    # an allowed SPA can read the structured 500 and correlation id.
    origin = request.headers.get("Origin")
    allowed_origins = get_settings().cors_origins
    if origin is not None and ("*" in allowed_origins or origin in allowed_origins):
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Expose-Headers"] = ", ".join(CORS_EXPOSE_HEADERS)
        response.headers.add_vary_header("Origin")
    return response


async def password_capacity_handler(request: Request, exc: Exception) -> JSONResponse:
    """Keep Argon2 bursts from queuing memory-hard work or blocking the loop."""
    # Exception-handler registration guarantees this type; the assert keeps
    # mypy narrowing without a redundant runtime branch.
    assert isinstance(exc, PasswordWorkCapacityError)  # noqa: S101 — handler registration fixes this type
    return JSONResponse(
        status_code=429,
        content={
            "detail": "Password service is busy — please retry shortly.",
            "code": ERROR_CODES_BY_STATUS[429],
        },
        headers={"Retry-After": "1"},
    )


async def healthz() -> HealthStatusOut:
    """Liveness: the process is up. Unauthenticated, no dependencies."""
    return HealthStatusOut(status="ok")


async def readyz() -> ReadinessStatusOut | JSONResponse:
    """Readiness: the DB pool can serve a query (SELECT 1)."""
    if not _production_singleton_lease_healthy:
        return JSONResponse(
            status_code=503,
            content=ReadinessUnavailableOut(status="unavailable").model_dump(mode="json"),
        )
    try:
        async with get_sessionmaker()() as db:
            await db.execute(text("SELECT 1"))
    except Exception:
        logger.exception("readiness probe failed")
        return JSONResponse(
            status_code=503,
            content=ReadinessUnavailableOut(status="unavailable").model_dump(mode="json"),
        )
    return ReadinessStatusOut(status="ready")


# Mutations whose Idempotency-Key the server REQUIRES (see
# services.idempotency.required_idempotency_key). FastAPI infers the header's
# OpenAPI "required" flag from the dependency parameter's None default, so it
# publishes optional even where a keyless request is a guaranteed 422 — the
# generated contract must tell clients the truth.
_REQUIRED_IDEMPOTENCY_HEADER_ROUTES = (
    ("/api/finance/new", "post"),
    ("/api/feeding/dispense", "post"),
    ("/api/feeding/mix", "post"),
    ("/api/feeding/inventory/{item_id}/add", "post"),
    ("/api/feeding/records/{record_id}/void", "post"),
    ("/api/health/events/{event_id}/void", "post"),
    # herd-round-deferrals-and-spacing (R29, D8): voiding a 'Not fit today'
    # mark. tests/test_contract_drift.py checks that this tuple is exactly
    # the routes that depend on required_idempotency_key, and that the
    # frontend registry covers each one.
    ("/api/health/fitness-marks/{mark_id}/void", "post"),
    ("/api/purchases/new", "post"),
    ("/api/auth/farms", "post"),
)


def _publish_required_idempotency_headers(app: FastAPI) -> None:
    default_openapi = app.openapi
    request_validation_schema = RequestValidationErrorOut.model_json_schema(
        ref_template="#/components/schemas/{model}"
    )
    request_validation_definitions = request_validation_schema.pop("$defs", {})

    def openapi_with_required_headers() -> dict[str, Any]:
        schema = default_openapi()
        # Router-wide 422 docs intentionally use a oneOf for domain
        # ErrorOuts and the sanitised request-validation list. FastAPI only
        # registers components it discovers through response_model/model;
        # adding a model there would merge a sibling $ref into the oneOf and
        # incorrectly make domain-error strings invalid. Register this exact
        # custom handler shape explicitly instead.
        components = schema.setdefault("components", {}).setdefault("schemas", {})
        for name, definition in request_validation_definitions.items():
            components.setdefault(name, definition)
        components.setdefault("RequestValidationErrorOut", request_validation_schema)
        for path, method in _REQUIRED_IDEMPOTENCY_HEADER_ROUTES:
            for parameter in schema["paths"][path][method]["parameters"]:
                if parameter.get("name") == "Idempotency-Key" and parameter.get("in") == "header":
                    parameter["required"] = True
                    # FastAPI derives the parameter schema from the Optional
                    # dependency default, leaving ``anyOf: [string, null]``
                    # even though a missing key is a 422 on these routes.
                    # Drop the null arm (keeping the validated bounds) so
                    # generated clients type the header as the mandatory
                    # string it is.
                    parameter["schema"] = {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_IDEMPOTENCY_KEY_LENGTH,
                        "pattern": IDEMPOTENCY_KEY_PATTERN,
                    }
        # A protected 401 is an HTTP Bearer challenge, not merely a JSON
        # error. Apply the header only where FastAPI published HTTPBearer
        # security; public credential-entry 401s must not claim it.
        for methods in schema.get("paths", {}).values():
            for operation in methods.values():
                if not isinstance(operation, dict):
                    continue
                if {"HTTPBearer": []} not in operation.get("security", []):
                    continue
                unauthorized = operation.get("responses", {}).get("401")
                if not isinstance(unauthorized, dict):
                    continue
                unauthorized.setdefault("headers", {})["WWW-Authenticate"] = {
                    "description": "Bearer authentication challenge",
                    "schema": {"type": "string", "example": "Bearer"},
                }
        return schema

    app.openapi = openapi_with_required_headers  # type: ignore[method-assign]


async def metrics_endpoint() -> Response:
    """Prometheus text exposition for internal scrapers (never under /api)."""
    return Response(content=metrics.render(), media_type=metrics.CONTENT_TYPE_LATEST)


def create_app() -> FastAPI:
    _configure_logging()
    settings = get_settings()
    metrics.configure(enabled=settings.metrics_enabled)
    # Fail fast (and loudly, with the single-replica explanation) if the
    # configured limiter backend does not exist. Settings validation rejects
    # unknown values first; this keeps the seam honest for direct Settings()
    # construction.
    ratelimit.build_limiter_backend()
    is_production = settings.environment == "production"
    # Interactive docs and the raw schema are dev conveniences; in production
    # they disclose the full API surface, so they are not served at all.
    app = FastAPI(
        title="Goat Farm Management API",
        version="2.0.0",
        lifespan=lifespan,
        docs_url=None if is_production else "/docs",
        redoc_url=None if is_production else "/redoc",
        openapi_url=None if is_production else "/openapi.json",
    )
    _publish_required_idempotency_headers(app)
    app.add_exception_handler(RequestValidationError, request_validation_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(PasswordWorkCapacityError, password_capacity_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
    app.add_middleware(
        RequestBodyLimitMiddleware,
        max_bytes=settings.max_request_body_bytes,
        max_target_bytes=settings.max_request_target_bytes,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        # Enumerated (not "*") so the credentialed preflight surface matches
        # exactly what the API and SPA use.
        allow_methods=CORS_METHODS,
        allow_headers=CORS_HEADERS,
        expose_headers=CORS_EXPOSE_HEADERS,
    )
    trusted = [h.strip() for h in settings.trusted_proxy_hosts.split(",") if h.strip()]
    if trusted:
        # Only honor X-Forwarded-For when it arrives from a configured proxy;
        # with the default (trust nothing) a client can spoof the header but
        # it is ignored, so it can't steer the auth rate limiter.
        app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=trusted)
    # add_middleware prepends, so this sits outside CORS and ProxyHeaders — but NOT outermost: the
    # request_id middleware registered just below is the true outermost layer. The security property
    # that matters is preserved and verified: TrustedHost stays OUTSIDE CORS, so CORS's
    # short-circuited preflight responses can never skip Host validation — the fingerprinting oracle
    # on which hosts the app accepts. Every routed request is Host-checked before anything inside
    # CORS sees it.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)

    def _route_template(request: Request) -> str:
        """Route *template* for metrics/labels (bounded), not the raw path."""
        route = request.scope.get("route")
        path = getattr(route, "path", None)
        return path if isinstance(path, str) and path else "unmatched"

    @app.middleware("http")
    async def request_id_middleware(
        request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        # Honor a well-formed inbound ID (proxy/load-balancer correlation);
        # anything else gets a fresh UUID so client input can't forge logs.
        incoming = request.headers.get("X-Request-ID", "")
        request_id = incoming if _REQUEST_ID_RE.fullmatch(incoming) else uuid.uuid4().hex
        token = _request_id_var.set(request_id)
        # Also on the request: an unhandled error is rendered by
        # ServerErrorMiddleware, outside this middleware and after the
        # contextvar below is reset.
        request.state.request_id = request_id
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            # Read-only hook: the idempotency service (out of rewrite scope
            # here) marks every replayed response with this header, so
            # counting it at the middleware covers every idempotent mutation
            # without touching the service or its callers.
            if response.headers.get("Idempotency-Replayed") == "true":
                metrics.record_idempotency_replay()
            _apply_baseline_response_headers(request, response, request_id)
            return response
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            metrics.observe_http_request(
                _metrics_method(request),
                _route_template(request),
                status_code,
                duration_ms / 1000,
            )
            logger.info(
                "request method=%s path=%s status=%d duration_ms=%.2f",
                request.method,
                _log_safe_path(request.url.path),
                status_code,
                duration_ms,
            )
            _request_id_var.reset(token)

    app.get(
        "/healthz",
        response_model=HealthStatusOut,
        include_in_schema=True,
    )(healthz)
    app.get(
        "/readyz",
        response_model=ReadinessStatusOut,
        responses={
            503: {
                "model": ReadinessUnavailableOut,
                "description": "Database connection unavailable",
            }
        },
        include_in_schema=True,
    )(readyz)
    app.include_router(operational_metrics.router)
    app.include_router(auth.router)
    app.include_router(animals.router)
    app.include_router(buckets.router)
    app.include_router(breeding.router)
    app.include_router(kidding.router)
    app.include_router(health.router)
    app.include_router(test_results.router)
    app.include_router(quarantine.router)
    app.include_router(medicines.router)
    app.include_router(tasks.router)
    app.include_router(feeding.router)
    app.include_router(finance.router)
    app.include_router(purchases.router)
    app.include_router(dashboard.router)
    app.include_router(team.router)
    app.include_router(simulation.router)
    app.include_router(planner.router)
    app.include_router(ops_simulation.router)
    app.include_router(screening.router)
    app.include_router(owner.router)
    return app


app = create_app()
