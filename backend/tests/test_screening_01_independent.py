"""Independent tests for screening-01 (be-screening-pipeline-1).

The finding: an uploaded photo that the worker had not ingested within its
form's horizon (presign expiry + 1 h, 75 minutes by default) was labelled
'presigned upload never arrived (URL expired)' by an age-only sweep, and the
API's raw cleanup permanently deleted its bytes at the same instant. That
happened when the farm's daily AI budget was spent (its uploads were never
claimed), when the single worker fell behind, and to photos claimed but not
yet reached inside a long cycle.

These tests drive the real worker cycle, the real raw-cleanup saga, the real
worker loop and the upload API against the repo's in-memory storage doubles
(never real S3). Every clock the decision paths read is pinned: the pipeline's
``utcnow`` and the cleanup's ``now``. Two columns are still stamped by the ORM
with the wall clock, so the tests keep the wall clock out of every decision,
whatever the date they run on: each pinned local day a farm screens on after
its first one gets an explicit durable budget counter (the claim then never
falls back to counting wall-clock-dated run rows), and an ERROR row's
hourly back-off clock (``updated_at``) is stamped with the pinned instant of
its failure before the test relies on that back-off.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from random import Random
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.api.screening as screening_api
import app.main as main_module
from app import worker
from app.core.config import ScreeningRuntimeSettings, ScreeningWorkerSettings, Settings
from app.db import get_sessionmaker
from app.models import (
    Farm,
    ScreeningCrop,
    ScreeningDailyBudget,
    ScreeningFinding,
    ScreeningImage,
    ScreeningRun,
)
from app.services.screening import CycleSummary, pipeline
from app.services.screening.pipeline import (
    MAX_SCREENING_ATTEMPTS,
    pending_upload_abandoned_after,
    run_screening_cycle,
)
from app.services.screening.providers import ProviderAnswer, ProviderError
from app.services.screening.raw_cleanup import (
    RawCleanupSummary,
    raw_cleanup_deadline,
    run_raw_cleanup_batch,
)
from app.services.screening.rotation import ProviderRotation
from app.services.screening.s3 import (
    ScreeningObjectInfo,
    ScreeningStorage,
    ScreeningStorageError,
)

from .conftest import owner_with_farm
from .test_screening import (
    CountingProvider,
    FakeStorage,
    _assert_duplicate_endings_truthful,
    _claim_owner_of,
    _cycle_settings,
    _jpeg_bytes,
)
from .test_screening_never_arrived_report import _report

IST = ZoneInfo("Asia/Kolkata")
NEVER_ARRIVED = "presigned upload never arrived (URL expired)"
REMOVED_BEFORE_SCREENING = (
    "photo was removed from storage before it could be screened; upload it again"
)
STORAGE_UNAVAILABLE = (
    "object became unavailable from storage (deleted, changed, or lifecycle-expired)"
)
BUDGET_REACHED = (
    "Daily screening call budget reached; unfinished screening waits for the next local day"
)
# The API's default presigned-form lifetime plus the one-hour slack.
FORM_HORIZON = pending_upload_abandoned_after(_cycle_settings())


def _ist(day: int, hour: int, minute: int = 0) -> dt.datetime:
    """Naive UTC for a Nizamabad wall-clock time on <day> April 2027."""
    local = dt.datetime(2027, 4, day, hour, minute, tzinfo=IST)
    return local.astimezone(dt.UTC).replace(tzinfo=None)


class _Clock:
    """The pipeline's ``utcnow``, pinned and moved by hand."""

    def __init__(self, instant: dt.datetime) -> None:
        self.now = instant

    def __call__(self) -> dt.datetime:
        return self.now


@pytest.fixture()
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    pinned = _Clock(_ist(14, 10))
    monkeypatch.setattr(pipeline, "utcnow", pinned)
    return pinned


@dataclass
class _RecordingStorage(FakeStorage):
    """FakeStorage that records every HEAD probe and lets HEAD fail on demand."""

    head_probes: list[str] = field(default_factory=list)
    head_failures_remaining: int = 0

    def object_info(self, key: str) -> ScreeningObjectInfo | None:
        self.head_probes.append(key)
        if self.head_failures_remaining > 0:
            self.head_failures_remaining -= 1
            raise ScreeningStorageError("HEAD endpoint unreachable")
        return super().object_info(key)


def _token(name: str) -> str:
    # request_upload mints secrets.token_urlsafe(32): 43 URL-safe characters.
    return hashlib.sha256(name.encode()).hexdigest()[:43]


def _direct_upload(
    farm_id: int,
    storage: FakeStorage,
    name: str,
    *,
    registered_at: dt.datetime,
    photo: bytes | None,
    bucket: str = "BREEDING",
    timezone: str = "Asia/Kolkata",
) -> ScreeningImage:
    """A direct-POST registration as request_upload writes it.

    ``photo`` is what the phone delivered under the form's policy (token
    metadata and declared type); ``None`` means the bytes never arrived. The
    final raw purge falls due at issue + expiry + one hour, as the API sets it.
    """
    token = _token(f"{farm_id}-{name}")
    captured = registered_at.replace(tzinfo=dt.UTC).astimezone(ZoneInfo(timezone)).date()
    key = f"raw/{farm_id}/{captured.isoformat()}/{bucket}/{name}.jpg"
    if photo is not None:
        storage.objects[key] = photo
    storage.content_types[key] = "image/jpeg"
    storage.metadata[key] = {"screening-token": token}
    due = raw_cleanup_deadline(registered_at, _cycle_settings().screening_presign_expiry_seconds)
    return ScreeningImage(
        farm_id=farm_id,
        bucket=bucket,
        s3_bucket=storage.bucket,
        s3_key=key,
        upload_content_type="image/jpeg",
        upload_token=token,
        captured_date=captured,
        status="PENDING",
        created_at=registered_at,
        updated_at=registered_at,
        raw_cleanup_after=due,
        raw_cleanup_next_attempt_at=due,
    )


def _portrait(index: int) -> bytes:
    # Portrait photos screen healthy with one gate call each (crop detection
    # off); distinct sizes keep them from being skipped as duplicates.
    return _jpeg_bytes(500, 1000 + 7 * index)


async def _spend_whole_budget(farm_id: int, local_date: dt.date, cap: int) -> None:
    """The farm's earlier walkthrough already reserved the day's whole budget."""
    async with get_sessionmaker()() as db:
        db.add(ScreeningDailyBudget(farm_id=farm_id, local_date=local_date, reserved_calls=cap))
        await db.commit()


async def _open_budget_days(farm_id: int, *local_dates: dt.date) -> None:
    """Pinned local days the farm screens on, opened with nothing spent yet.

    An explicit counter is what the worker writes on a day's first provider
    call; with one in place the claim's budget check never falls back to
    counting run rows, which the ORM dates with the wall clock.
    """
    async with get_sessionmaker()() as db:
        for local_date in local_dates:
            db.add(ScreeningDailyBudget(farm_id=farm_id, local_date=local_date, reserved_calls=0))
        await db.commit()


async def _failed_at(image_id: int, instant: dt.datetime) -> None:
    """Stamp an ERROR row's back-off clock with its (pinned) failure time."""
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ScreeningImage).where(ScreeningImage.id == image_id).values(updated_at=instant)
        )
        await db.commit()


async def _cycle(
    settings: ScreeningRuntimeSettings, storage: FakeStorage, provider: CountingProvider
) -> CycleSummary:
    async with get_sessionmaker()() as db:
        return await run_screening_cycle(db, settings, storage, ProviderRotation([provider]))


async def _rows(farm_id: int) -> dict[int, ScreeningImage]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(select(ScreeningImage).where(ScreeningImage.farm_id == farm_id))
        ).scalars()
        return {row.id: row for row in rows}


async def _skipped_count() -> int:
    async with get_sessionmaker()() as db:
        return int(
            await db.scalar(
                select(func.count())
                .select_from(ScreeningImage)
                .where(ScreeningImage.status == "SKIPPED")
            )
            or 0
        )


# ---------------------------------------------------------------------------
# The finding's failure scenario, through the upload API
# ---------------------------------------------------------------------------


async def test_walkthroughs_on_an_over_budget_day_lose_no_photo_end_to_end(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    """A Nizamabad farm on a three-call budget photographs four Breeding-pen
    goats at 09:00 and three Female-kid photos at 14:00 through the real
    upload API. Pre-fix the afternoon photos were never claimed, the 15:20
    raw cleanup purged them, the next cycle labelled them 'never arrived',
    and the fourth morning photo went to ERROR. Now every photo is stored at
    once, waits Pending for the farm's next local midnight with no attempt
    spent, and is screened over the next two local days: none is lost."""
    headers = await owner_with_farm(client, email="s01i-walkthrough@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_budget_days(farm_id, *(dt.date(2027, 4, day) for day in (14, 15, 16)))
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 3
    monkeypatch.setattr(screening_api, "get_settings", lambda: settings)
    storage = FakeStorage()
    provider = CountingProvider(name="s01i-walkthrough")

    async def walkthrough(
        bucket: str, count: int, registered_at: dt.datetime, first_photo: int
    ) -> tuple[int, list[int]]:
        batch = await client.post("/api/screening/batches", headers=headers)
        assert batch.status_code == 201, batch.text
        batch_id = int(batch.json()["id"])
        image_ids: list[int] = []
        for index in range(count):
            upload = await client.post(
                "/api/screening/uploads",
                json={
                    "batch_id": batch_id,
                    "bucket": bucket,
                    "file_name": f"pen photo {index}.jpg",
                    "content_type": "image/jpeg",
                    "file_size": 4096,
                },
                headers=headers,
            )
            assert upload.status_code == 201, upload.text
            image_ids.append(int(upload.json()["image_id"]))
        # The phones POST their bytes under each form's policy. The walk
        # happened at ``registered_at``: shift the API's own timestamps
        # there, keeping its exact form-expiry + slack purge deadline.
        async with get_sessionmaker()() as db:
            rows = (
                await db.execute(
                    select(ScreeningImage)
                    .where(ScreeningImage.id.in_(image_ids))
                    .order_by(ScreeningImage.id)
                )
            ).scalars()
            for index, row in enumerate(rows):
                assert row.status == "PENDING" and row.upload_token is not None
                assert row.raw_cleanup_next_attempt_at == row.raw_cleanup_after
                # The API's purge deadline is the very horizon the worker
                # judges 'never arrived' by (issue + expiry + one hour).
                window = row.raw_cleanup_after - row.created_at
                assert FORM_HORIZON - dt.timedelta(seconds=5) <= window <= FORM_HORIZON
                shift = registered_at - row.created_at
                row.created_at = registered_at
                row.updated_at = registered_at
                row.raw_cleanup_after += shift
                row.raw_cleanup_next_attempt_at = row.raw_cleanup_after
                storage.objects[row.s3_key] = _portrait(first_photo + index)
                storage.content_types[row.s3_key] = "image/jpeg"
                storage.metadata[row.s3_key] = {"screening-token": row.upload_token}
            await db.commit()
        return batch_id, image_ids

    morning_batch, morning = await walkthrough("BREEDING", 4, _ist(14, 9), 0)
    clock.now = _ist(14, 9, 5)
    first = await _cycle(settings, storage, provider)
    # The budget runs out inside the cycle: the fourth photo is stored and
    # waits, it does not fail.
    assert (first.claimed, first.healthy, first.budget_deferred, first.errors) == (4, 3, 1, 0)
    rows = await _rows(farm_id)
    fourth = rows[morning[3]]
    assert (fourth.status, fourth.error, fourth.screening_attempts) == ("PENDING", None, 0)
    assert fourth.next_attempt_at == _ist(15, 0)
    assert fourth.normalized_key is not None and fourth.normalized_key in storage.objects

    afternoon_batch, afternoon = await walkthrough("FEMALE_KIDS", 3, _ist(14, 14), 10)
    clock.now = _ist(14, 14, 5)
    second = await _cycle(settings, storage, provider)
    assert (second.claimed, second.budget_deferred, second.healthy) == (3, 3, 0)
    assert (second.errors, second.skipped, second.expired_uploads) == (0, 0, 0)
    assert provider.calls == 3
    rows = await _rows(farm_id)
    derivatives: dict[int, str] = {}
    for image_id in afternoon:
        row = rows[image_id]
        assert (row.status, row.error, row.screening_attempts) == ("PENDING", None, 0)
        assert row.next_attempt_at == _ist(15, 0)
        assert row.upload_token is None and row.s3_key not in storage.objects
        assert row.normalized_key is not None and row.normalized_key in storage.objects
        derivatives[image_id] = row.normalized_key
    derivatives[fourth.id] = fourth.normalized_key

    # 15:20 IST: every form (09:00 and 14:00 + 75 min) is past its horizon.
    clock.now = _ist(14, 15, 20)
    purge = await run_raw_cleanup_batch(get_sessionmaker(), storage, batch_size=25, now=clock.now)
    assert (purge.claimed, purge.completed, purge.failed) == (7, 7, 0)
    assert all(key in storage.objects for key in derivatives.values())
    for instant in (_ist(14, 15, 20), _ist(14, 23, 59)):
        clock.now = instant
        idle = await _cycle(settings, storage, provider)
        assert (idle.claimed, idle.expired_uploads) == (0, 0)
    assert await _skipped_count() == 0

    # 00:00 IST the next day: three more calls; the oldest waiting photos go
    # first and the last one waits for the following midnight.
    clock.now = _ist(15, 0)
    third = await _cycle(settings, storage, provider)
    assert (third.claimed, third.healthy, third.budget_deferred) == (4, 3, 1)
    rows = await _rows(farm_id)
    assert rows[afternoon[2]].status == "PENDING"
    assert rows[afternoon[2]].next_attempt_at == _ist(16, 0)
    clock.now = _ist(16, 0)
    fourth_day = await _cycle(settings, storage, provider)
    assert (fourth_day.claimed, fourth_day.healthy) == (1, 1)

    rows = await _rows(farm_id)
    assert {row.status for row in rows.values()} == {"HEALTHY"}
    assert provider.calls == 7
    # Each waiting photo was screened from the derivative stored on day one.
    for image_id, derivative in derivatives.items():
        assert rows[image_id].normalized_key == derivative
    listing = await client.get("/api/screening/batches", headers=headers)
    assert listing.status_code == 200, listing.text
    progress = {
        int(batch["id"]): (batch["images_uploaded"], batch["images_screened"])
        for batch in listing.json()["batches"]
    }
    assert progress == {morning_batch: (4, 4), afternoon_batch: (3, 3)}
    assert [row for row in await _report() if row["farm_id"] == farm_id] == []


@dataclass
class _CleanupMidCycleProvider(CountingProvider):
    """Healthy-answering provider whose first call happens two hours late:
    the API's raw cleanup runs at that moment, while the rest of the cycle's
    claimed photos are still waiting their turn (finding case c)."""

    storage: FakeStorage | None = None
    clock: _Clock | None = None
    late_by: dt.timedelta = dt.timedelta(hours=2)
    cleanups: list[RawCleanupSummary] = field(default_factory=list)
    objects_at_cleanup: set[str] = field(default_factory=set)

    async def complete(self, image_jpeg: bytes, system_prompt: str) -> ProviderAnswer:
        if not self.cleanups and self.storage is not None and self.clock is not None:
            self.clock.now += self.late_by
            self.cleanups.append(
                await run_raw_cleanup_batch(
                    get_sessionmaker(), self.storage, batch_size=25, now=self.clock.now
                )
            )
            self.objects_at_cleanup = set(self.storage.objects)
        return await super().complete(image_jpeg, system_prompt)


async def test_cleanup_during_a_long_cycle_spares_claimed_photos_not_yet_reached(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """Finding case (c): three live uploads are claimed together; the first
    provider call takes two hours, and the API's raw cleanup runs then, past
    every form's horizon. Pre-fix it purged the two photos the worker had
    claimed but not reached, whose HEAD then missed. Now their purge waits
    until the worker has stored them, and all three are screened."""
    headers = await owner_with_farm(client, email="s01i-mid-cycle@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    storage = FakeStorage()
    provider = _CleanupMidCycleProvider(name="s01i-slow", storage=storage, clock=clock)
    registered = clock.now - dt.timedelta(minutes=70)
    async with get_sessionmaker()() as db:
        images = [
            _direct_upload(
                farm_id, storage, f"slow-{i}", registered_at=registered, photo=_portrait(i)
            )
            for i in range(3)
        ]
        db.add_all(images)
        await db.commit()
        ids = [image.id for image in images]
        keys = [image.s3_key for image in images]

    summary = await _cycle(_cycle_settings(), storage, provider)

    assert len(provider.cleanups) == 1
    mid = provider.cleanups[0]
    # Only the photo already stored (its raw bytes gone) could be purged;
    # the two waiting their turn kept their only copy.
    assert mid.claimed <= 1 and mid.failed == 0
    assert keys[1] in provider.objects_at_cleanup and keys[2] in provider.objects_at_cleanup
    assert (summary.claimed, summary.healthy) == (3, 3)
    assert (summary.expired_uploads, summary.skipped, summary.errors) == (0, 0, 0)
    rows = await _rows(farm_id)
    assert [rows[image_id].status for image_id in ids] == ["HEALTHY"] * 3

    final = await run_raw_cleanup_batch(get_sessionmaker(), storage, batch_size=25, now=clock.now)
    assert final.claimed + mid.claimed == 3 and final.failed == 0
    rows = await _rows(farm_id)
    assert all(rows[image_id].raw_cleanup_completed_at is not None for image_id in ids)
    assert not any(key in storage.objects for key in keys)
    assert all(rows[image_id].normalized_key in storage.objects for image_id in ids)


async def test_over_budget_upload_past_its_form_horizon_is_kept_and_screened_next_day(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """The finding's own regression case: a real upload (object present) of
    a farm over its daily budget, which the worker reaches only three hours
    after its form was issued. The raw cleanup, run before the worker, must
    not purge it; the worker stores it and parks it Pending, re-probes
    nothing while it waits, and screens it from the derivative at midnight."""
    headers = await owner_with_farm(client, email="s01i-over-budget-late@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 2
    await _spend_whole_budget(farm_id, dt.date(2027, 4, 14), 2)
    await _open_budget_days(farm_id, dt.date(2027, 4, 15))
    storage = _RecordingStorage()
    provider = CountingProvider(name="s01i-late")
    async with get_sessionmaker()() as db:
        image = _direct_upload(
            farm_id, storage, "sick-goat", registered_at=_ist(14, 7), photo=_portrait(1)
        )
        db.add(image)
        await db.commit()
        image_id, raw_key = image.id, image.s3_key

    early = await run_raw_cleanup_batch(get_sessionmaker(), storage, batch_size=25, now=clock.now)
    assert early.claimed == 0 and raw_key in storage.objects

    summary = await _cycle(settings, storage, provider)
    assert (summary.claimed, summary.budget_deferred) == (1, 1)
    assert (summary.expired_uploads, summary.skipped, summary.errors) == (0, 0, 0)
    assert provider.calls == 0
    row = (await _rows(farm_id))[image_id]
    assert (row.status, row.error, row.screening_attempts) == ("PENDING", None, 0)
    assert row.next_attempt_at == _ist(15, 0)
    assert row.upload_token is None and raw_key not in storage.objects
    derivative = row.normalized_key
    assert derivative is not None and derivative in storage.objects

    probes, downloads, uploads = (
        len(storage.head_probes),
        len(storage.download_attempts),
        len(storage.uploaded),
    )
    for instant in (_ist(14, 11), _ist(14, 18), _ist(14, 23, 59)):
        clock.now = instant
        assert (await _cycle(settings, storage, provider)).claimed == 0
    # Waiting is idle: no re-probe, no re-download, no second derivative.
    assert (len(storage.head_probes), len(storage.download_attempts)) == (probes, downloads)
    assert len(storage.uploaded) == uploads

    purge = await run_raw_cleanup_batch(get_sessionmaker(), storage, batch_size=25, now=clock.now)
    assert (purge.claimed, purge.completed) == (1, 1)
    assert derivative in storage.objects

    clock.now = _ist(15, 0)
    resumed = await _cycle(settings, storage, provider)
    assert (resumed.claimed, resumed.healthy) == (1, 1)
    assert provider.calls == 1
    assert storage.head_probes[-1] == derivative
    row = (await _rows(farm_id))[image_id]
    assert (row.status, row.screening_attempts, row.normalized_key) == ("HEALTHY", 1, derivative)


@pytest.mark.parametrize(
    ("timezone", "refused_at", "reopens_at"),
    [
        # 23:59:59.999999 IST: the refused day ends one microsecond later.
        ("Asia/Kolkata", dt.datetime(2027, 4, 14, 18, 29, 59, 999_999), _ist(15, 0)),
        # 25 October 2026 is 25 hours long in London (BST ends).
        ("Europe/London", dt.datetime(2026, 10, 25, 12), dt.datetime(2026, 10, 26)),
        # 8 March 2026 is 23 hours long in New York (EDT starts).
        ("America/New_York", dt.datetime(2026, 3, 8, 12), dt.datetime(2026, 3, 9, 4)),
        # UTC+14: the farm's day turns over at 10:00 UTC.
        ("Pacific/Kiritimati", dt.datetime(2027, 4, 14, 9, 59, 59), dt.datetime(2027, 4, 14, 10)),
    ],
    ids=["ist-last-microsecond", "london-dst-end", "new-york-dst-start", "utc-plus-14"],
)
async def test_a_deferred_photo_waits_exactly_until_its_own_farms_local_midnight(
    client: httpx.AsyncClient,
    clock: _Clock,
    timezone: str,
    refused_at: dt.datetime,
    reopens_at: dt.datetime,
) -> None:
    headers = await owner_with_farm(client, email=f"s01i-tz-{timezone.lower()}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    zone = ZoneInfo(timezone)
    local_day = refused_at.replace(tzinfo=dt.UTC).astimezone(zone).date()
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 5
    storage = FakeStorage()
    provider = CountingProvider(name="s01i-tz")
    async with get_sessionmaker()() as db:
        await db.execute(update(Farm).where(Farm.id == farm_id).values(timezone=timezone))
        db.add(ScreeningDailyBudget(farm_id=farm_id, local_date=local_day, reserved_calls=5))
        image = _direct_upload(
            farm_id,
            storage,
            "tz",
            registered_at=refused_at - dt.timedelta(minutes=10),
            photo=_portrait(2),
            timezone=timezone,
        )
        db.add(image)
        await db.commit()
        image_id = image.id

    clock.now = refused_at
    deferred = await _cycle(settings, storage, provider)
    assert (deferred.claimed, deferred.budget_deferred) == (1, 1)
    row = (await _rows(farm_id))[image_id]
    assert (row.status, row.next_attempt_at) == ("PENDING", reopens_at)

    clock.now = reopens_at - dt.timedelta(microseconds=1)
    assert (await _cycle(settings, storage, provider)).claimed == 0
    clock.now = reopens_at
    resumed = await _cycle(settings, storage, provider)
    assert (resumed.claimed, resumed.healthy, provider.calls) == (1, 1, 1)


# ---------------------------------------------------------------------------
# The worker loop, run for real
# ---------------------------------------------------------------------------


def _worker_settings(
    *, cap: int, per_cycle: int = 2, crop_detection: bool = False
) -> ScreeningWorkerSettings:
    return ScreeningWorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        screening_enabled=True,
        s3_bucket="goat-photos",
        s3_access_key_id=SecretStr("worker-access-key"),
        s3_secret_access_key=SecretStr("worker-secret-key"),
        screening_anthropic_api_key=SecretStr("provider-key"),
        screening_poll_interval_seconds=300,
        screening_max_images_per_cycle=per_cycle,
        screening_worker_health_max_age_seconds=900,
        screening_crop_detection_enabled=crop_detection,
        screening_daily_call_budget_per_farm=cap,
    )


async def _run_worker_loop_until_it_rests(
    monkeypatch: pytest.MonkeyPatch,
    settings: ScreeningWorkerSettings,
    storage: FakeStorage,
    provider: CountingProvider,
) -> tuple[list[int], list[int]]:
    """Run the worker's real loop over real cycles until it waits a whole
    poll interval; return each cycle's claim count and each wait."""
    stop = asyncio.Event()
    waits: list[int] = []
    claimed: list[int] = []
    # The very function the worker module imported (via the package).
    real_cycle = run_screening_cycle

    async def counted_cycle(
        db: AsyncSession,
        cycle_settings: ScreeningRuntimeSettings,
        cycle_storage: ScreeningStorage,
        rotation: ProviderRotation,
    ) -> CycleSummary:
        summary = await real_cycle(db, cycle_settings, cycle_storage, rotation)
        claimed.append(summary.claimed)
        return summary

    async def record_wait(_stop: asyncio.Event, wait_seconds: int) -> None:
        waits.append(wait_seconds)
        if wait_seconds == settings.screening_poll_interval_seconds or len(waits) >= 12:
            stop.set()

    monkeypatch.setattr(worker, "run_screening_cycle", counted_cycle)
    monkeypatch.setattr(worker, "_wait_for_stop", record_wait)
    monkeypatch.setattr(worker, "_publish_heartbeat", lambda *_args, **_kwargs: None)
    exit_code = await worker._run_cycles(
        stop,
        settings,
        get_sessionmaker(),
        storage,
        ProviderRotation([provider]),
        settings.screening_poll_interval_seconds,
    )
    assert exit_code == 0
    return claimed, waits


async def test_the_real_worker_loop_drains_an_over_budget_backlog_back_to_back_then_rests(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    """Five fresh uploads of an over-budget farm and three abandoned forms,
    two photos a cycle: the loop runs cycles back to back while they are
    full, every photo leaves the queue (stored and parked, or ended as
    'never arrived' after its probe), and the loop then rests the whole poll
    interval. Pre-fix the first cycle claimed nothing and slept 300 s."""
    headers = await owner_with_farm(client, email="s01i-loop@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _worker_settings(cap=1)
    await _spend_whole_budget(farm_id, dt.date(2027, 4, 14), 1)
    storage = FakeStorage()
    provider = CountingProvider(name="s01i-loop")
    async with get_sessionmaker()() as db:
        fresh = [
            _direct_upload(
                farm_id,
                storage,
                f"fresh-{i}",
                registered_at=clock.now - dt.timedelta(minutes=5),
                photo=_portrait(20 + i),
            )
            for i in range(5)
        ]
        abandoned = [
            _direct_upload(
                farm_id,
                storage,
                f"abandoned-{i}",
                registered_at=clock.now - dt.timedelta(hours=3),
                photo=None,
            )
            for i in range(3)
        ]
        db.add_all([*fresh, *abandoned])
        await db.commit()
        fresh_ids = {image.id for image in fresh}
        abandoned_ids = {image.id for image in abandoned}

    claimed, waits = await _run_worker_loop_until_it_rests(monkeypatch, settings, storage, provider)

    assert claimed == [2, 2, 2, 2, 0]
    assert waits == [worker.BACKLOG_CONTINUE_SECONDS] * 4 + [300]
    assert provider.calls == 0
    rows = await _rows(farm_id)
    for image_id in fresh_ids:
        assert (rows[image_id].status, rows[image_id].error) == ("PENDING", None)
        assert rows[image_id].next_attempt_at == _ist(15, 0)
        assert rows[image_id].normalized_key in storage.objects
    for image_id in abandoned_ids:
        assert (rows[image_id].status, rows[image_id].error) == ("SKIPPED", NEVER_ARRIVED)


# ---------------------------------------------------------------------------
# The raw cleanup saga over every state the worker leaves behind
# ---------------------------------------------------------------------------

# name: (status, error, attempts, ingested, tokened, tombstoned, purged while screening is on)
_CLEANUP_SHAPES: dict[str, tuple[str, str | None, int, bool, bool, bool, bool]] = {
    "pending-upload": ("PENDING", None, 0, False, True, False, False),
    "pending-legacy-tokenless": ("PENDING", None, 0, False, False, False, False),
    "pending-last-attempt-left": (
        "PENDING",
        None,
        MAX_SCREENING_ATTEMPTS - 1,
        False,
        True,
        False,
        False,
    ),
    "pending-out-of-attempts": ("PENDING", None, MAX_SCREENING_ATTEMPTS, False, True, False, True),
    "pending-waiting-for-budget": ("PENDING", None, 0, True, False, False, True),
    "processing-upload": ("PROCESSING", None, 1, False, True, False, False),
    "processing-final-attempt": (
        "PROCESSING",
        None,
        MAX_SCREENING_ATTEMPTS,
        False,
        True,
        False,
        False,
    ),
    "processing-stored": ("PROCESSING", None, 1, True, False, False, True),
    "error-upload-retryable": (
        "ERROR",
        "photo storage could not be reached",
        2,
        False,
        True,
        False,
        False,
    ),
    "error-raw-delete-failed": ("ERROR", "raw delete failed", 1, True, True, False, True),
    "error-upload-exhausted": (
        "ERROR",
        "storage failed; terminal after 5 attempts",
        5,
        False,
        True,
        False,
        True,
    ),
    "skipped-never-arrived": ("SKIPPED", NEVER_ARRIVED, 1, False, True, False, True),
    "healthy": ("HEALTHY", None, 1, True, False, False, True),
    "flagged": ("FLAGGED", None, 1, True, False, False, True),
    "unassessable": ("UNASSESSABLE", "photo quality too poor", 1, True, False, False, True),
    "retention-fenced-upload": ("PENDING", None, 0, False, True, True, False),
}


@pytest.mark.parametrize("screening_enabled", [True, False], ids=["screening-on", "screening-off"])
async def test_raw_cleanup_over_every_worker_state_postpones_only_bytes_a_worker_will_ingest(
    client: httpx.AsyncClient, clock: _Clock, screening_enabled: bool
) -> None:
    """With screening on, the purge waits exactly for rows a worker will
    still claim to ingest; a stored photo (even one parked for budget or
    whose eager raw delete failed), a terminal row and a row out of attempts
    are purged as before. With screening off everything due is purged, as
    pre-fix. A postponed obligation is left untouched (no lease, no attempt),
    a retention-fenced row is never this saga's, and repeat passes are
    idempotent. Derivatives are never touched."""
    headers = await owner_with_farm(client, email=f"s01i-cleanup-{screening_enabled}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    due = clock.now - dt.timedelta(minutes=1)
    storage = FakeStorage()
    ids: dict[str, int] = {}
    raw_keys: dict[str, str] = {}
    derivatives: dict[str, str] = {}
    async with get_sessionmaker()() as db:
        for name, (
            status,
            error,
            attempts,
            ingested,
            tokened,
            fenced,
            _,
        ) in _CLEANUP_SHAPES.items():
            key = f"raw/{farm_id}/2027-04-14/BREEDING/{name}.jpg"
            derivative = f"screening/{farm_id}/2027-04-14/v2/images/{name}.jpg"
            image = ScreeningImage(
                farm_id=farm_id,
                bucket="BREEDING",
                s3_bucket=storage.bucket,
                s3_key=key,
                captured_date=dt.date(2027, 4, 14),
                status=status,
                error=error,
                screening_attempts=attempts,
                upload_token=_token(name) if tokened else None,
                upload_content_type="image/jpeg" if tokened else None,
                normalized_key=derivative if ingested else None,
                sha256=hashlib.sha256(name.encode()).hexdigest() if ingested else None,
                next_attempt_at=_ist(15, 0) if name == "pending-waiting-for-budget" else None,
                retention_tombstoned_at=clock.now if fenced else None,
                created_at=due - FORM_HORIZON,
                updated_at=due - FORM_HORIZON,
                raw_cleanup_after=due,
                raw_cleanup_next_attempt_at=due,
            )
            db.add(image)
            await db.flush()
            ids[name], raw_keys[name] = image.id, key
            storage.objects[key] = b"raw upload bytes"
            if ingested:
                derivatives[name] = derivative
                storage.objects[derivative] = b"sanitised derivative"
        await db.commit()

    purged = {
        name
        for name, shape in _CLEANUP_SHAPES.items()
        if not shape[5] and (shape[6] or not screening_enabled)
    }
    first = await run_raw_cleanup_batch(
        get_sessionmaker(),
        storage,
        batch_size=50,
        now=clock.now,
        postpone_awaiting_ingest=screening_enabled,
    )
    assert (first.claimed, first.completed, first.failed) == (len(purged), len(purged), 0)
    again = await run_raw_cleanup_batch(
        get_sessionmaker(),
        storage,
        batch_size=50,
        now=clock.now + dt.timedelta(hours=7),
        postpone_awaiting_ingest=screening_enabled,
    )
    assert again.claimed == 0

    rows = await _rows(farm_id)
    for name in _CLEANUP_SHAPES:
        row = rows[ids[name]]
        if name in purged:
            assert raw_keys[name] not in storage.objects, name
            assert row.raw_cleanup_completed_at is not None, name
        else:
            assert raw_keys[name] in storage.objects, name
            assert row.raw_cleanup_completed_at is None, name
            assert row.raw_cleanup_attempts == 0, name
            assert row.raw_cleanup_next_attempt_at == due, name
    assert all(key in storage.objects for key in derivatives.values())


async def _run_api_cleanup_loop_once(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, storage: FakeStorage
) -> RawCleanupSummary:
    """Run the API's real maintenance loop until its first pass returned.

    The loop calls the real saga through a spy that only records each
    finished page, so the wait ends exactly when the first pass is done.
    """
    real_batch = run_raw_cleanup_batch  # the saga app.main imports
    pages: list[RawCleanupSummary] = []

    async def recorded_batch(
        session_factory: async_sessionmaker[AsyncSession],
        page_storage: ScreeningStorage,
        *,
        batch_size: int,
        **options: Any,
    ) -> RawCleanupSummary:
        page = await real_batch(session_factory, page_storage, batch_size=batch_size, **options)
        pages.append(page)
        return page

    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "storage_for_settings", lambda _settings: storage)
    monkeypatch.setattr(main_module, "run_raw_cleanup_batch", recorded_batch)
    task = asyncio.create_task(
        main_module._screening_raw_cleanup_loop(
            interval_seconds=3_600, batch_size=10, max_batches=2
        )
    )
    try:
        for _ in range(1_200):
            if pages:
                break
            await asyncio.sleep(0.05)
        else:
            pytest.fail("the API raw-cleanup loop never finished its first pass")
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    return pages[0]


@pytest.mark.parametrize("screening_enabled", [True, False], ids=["screening-on", "screening-off"])
async def test_the_api_maintenance_loop_purges_unstored_uploads_only_with_screening_off(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, screening_enabled: bool
) -> None:
    """End to end through app.main's real loop and the real saga: with
    screening off nothing will ever ingest an upload, so its purge runs at
    the deadline exactly as before screening-01; with screening on, the same
    upload keeps its bytes for the worker. A screened row due at the same
    time is purged either way."""
    headers = await owner_with_farm(client, email=f"s01i-api-loop-{screening_enabled}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _cycle_settings()
    settings.screening_enabled = screening_enabled
    storage = FakeStorage()
    # This loop reads the real clock, so the obligations are due in real time.
    due = dt.datetime.now(dt.UTC).replace(tzinfo=None) - dt.timedelta(minutes=1)
    registered = due - FORM_HORIZON
    async with get_sessionmaker()() as db:
        waiting = _direct_upload(
            farm_id, storage, "unstored", registered_at=registered, photo=_portrait(3)
        )
        screened = _direct_upload(
            farm_id, storage, "screened", registered_at=registered, photo=_portrait(4)
        )
        screened.status = "HEALTHY"
        screened.upload_token = None
        screened.upload_content_type = None
        screened.normalized_key = f"screening/{farm_id}/derivative.jpg"
        screened.sha256 = "c" * 64
        screened.screening_attempts = 1
        db.add_all([waiting, screened])
        await db.commit()
        waiting_id, waiting_key = waiting.id, waiting.s3_key
        sentinel_id = screened.id

    page = await _run_api_cleanup_loop_once(monkeypatch, settings, storage)

    rows = await _rows(farm_id)
    assert rows[sentinel_id].raw_cleanup_completed_at is not None
    row = rows[waiting_id]
    if screening_enabled:
        assert (page.claimed, page.completed) == (1, 1)
        assert waiting_key in storage.objects
        assert waiting_key not in storage.deleted_permanently
        assert row.raw_cleanup_completed_at is None and row.raw_cleanup_attempts == 0
    else:
        assert (page.claimed, page.completed) == (2, 2)
        assert waiting_key not in storage.objects
        assert waiting_key in storage.deleted_permanently
        assert row.raw_cleanup_completed_at is not None


# ---------------------------------------------------------------------------
# 'Never arrived' only on storage evidence, and the operator's report
# ---------------------------------------------------------------------------


async def test_unscreened_endings_are_storage_facts_and_the_report_lists_their_pens(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """One over-budget farm, three uploads all registered three hours ago:
    a Quarantine form whose phone never uploaded, a Female-kid photo whose
    raw bytes a screening-off cleanup purged before any worker stored them,
    and a Delivery-pen photo that did arrive. The worker ends the first as
    'never arrived' and the second as 'removed before screening' (both after
    probing storage), and stores the third to wait for budget. The read-only
    report lists exactly the two lost pens; the waiting photo is not lost."""
    headers = await owner_with_farm(client, email="s01i-report@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 1
    await _spend_whole_budget(farm_id, dt.date(2027, 4, 14), 1)
    storage = _RecordingStorage()
    registered = clock.now - dt.timedelta(hours=3)
    async with get_sessionmaker()() as db:
        never = _direct_upload(
            farm_id, storage, "never", registered_at=registered, photo=None, bucket="QUARANTINE"
        )
        purged = _direct_upload(
            farm_id,
            storage,
            "purged",
            registered_at=registered,
            photo=_portrait(5),
            bucket="FEMALE_KIDS",
        )
        arrived = _direct_upload(
            farm_id,
            storage,
            "arrived",
            registered_at=registered,
            photo=_portrait(6),
            bucket="DELIVERY",
        )
        db.add_all([never, purged, arrived])
        await db.commit()
        ids = {"never": never.id, "purged": purged.id, "arrived": arrived.id}
        keys = {"never": never.s3_key, "purged": purged.s3_key, "arrived": arrived.s3_key}

    # A deployment that ran with screening switched off purges on schedule.
    # Only the purged row is due: the others' deadlines move past this pass.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(ScreeningImage)
            .where(ScreeningImage.id.in_([ids["never"], ids["arrived"]]))
            .values(raw_cleanup_next_attempt_at=clock.now + dt.timedelta(days=1))
        )
        await db.commit()
    off = await run_raw_cleanup_batch(
        get_sessionmaker(), storage, batch_size=10, now=clock.now, postpone_awaiting_ingest=False
    )
    assert (off.claimed, off.completed) == (1, 1)
    assert keys["purged"] not in storage.objects

    summary = await _cycle(settings, storage, CountingProvider(name="s01i-report"))
    assert summary.claimed == 3
    assert (summary.expired_uploads, summary.skipped, summary.budget_deferred) == (1, 1, 1)
    assert sorted(storage.head_probes) == sorted(keys.values())
    rows = await _rows(farm_id)
    assert (rows[ids["never"]].status, rows[ids["never"]].error) == ("SKIPPED", NEVER_ARRIVED)
    assert (rows[ids["purged"]].status, rows[ids["purged"]].error) == (
        "SKIPPED",
        REMOVED_BEFORE_SCREENING,
    )
    assert (rows[ids["arrived"]].status, rows[ids["arrived"]].error) == ("PENDING", None)

    # Terminal endings are never probed again.
    probes = len(storage.head_probes)
    clock.now += dt.timedelta(hours=1)
    assert (await _cycle(settings, storage, CountingProvider(name="s01i-report"))).claimed == 0
    assert len(storage.head_probes) == probes

    report = [row for row in await _report() if row["farm_id"] == farm_id]
    assert [(row["pen"], row["reason"], row["photos"], row["image_ids"]) for row in report] == [
        ("FEMALE_KIDS", "removed before screening", 1, [ids["purged"]]),
        ("QUARANTINE", "never arrived", 1, [ids["never"]]),
    ]
    assert {row["photo_date"] for row in report} == {dt.date(2027, 4, 14)}


async def test_a_tokenless_legacy_upload_without_an_object_is_never_called_never_arrived(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """A registration from before direct uploads has no form, so storage
    cannot prove it 'never arrived' whatever its age: a miss is a storage
    error that spends attempts and ends after five, exactly as pre-fix."""
    headers = await owner_with_farm(client, email="s01i-legacy@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    storage = FakeStorage()
    async with get_sessionmaker()() as db:
        legacy = _direct_upload(
            farm_id, storage, "legacy", registered_at=clock.now - dt.timedelta(days=30), photo=None
        )
        legacy.upload_token = None
        legacy.upload_content_type = None
        db.add(legacy)
        await db.commit()
        legacy_id = legacy.id

    provider = CountingProvider(name="s01i-legacy")
    for attempt in range(1, MAX_SCREENING_ATTEMPTS + 1):
        summary = await _cycle(_cycle_settings(), storage, provider)
        assert (summary.claimed, summary.errors, summary.expired_uploads) == (1, 1, 0)
        row = (await _rows(farm_id))[legacy_id]
        assert (row.status, row.screening_attempts) == ("ERROR", attempt)
        assert row.error is not None and row.error.startswith(STORAGE_UNAVAILABLE)
        await _failed_at(legacy_id, clock.now)
        clock.now += dt.timedelta(hours=2)  # past the hourly error back-off
    assert row.error == f"{STORAGE_UNAVAILABLE}; terminal after {MAX_SCREENING_ATTEMPTS} attempts"
    assert (await _cycle(_cycle_settings(), storage, provider)).claimed == 0
    assert provider.calls == 0


# ---------------------------------------------------------------------------
# Neighbouring cases: error retries, evidence, fairness and isolation
# ---------------------------------------------------------------------------


async def test_an_over_budget_upload_that_hit_a_storage_outage_is_retried_after_backoff_and_kept(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """A storage outage turns a fresh upload ERROR before it is stored, on a
    day its farm is over budget. Pre-fix nothing retried it that day (the
    budget held the farm back) and the raw cleanup purged its bytes at the
    form's deadline. Now the purge waits; the hourly retry, still honoured,
    stores it whatever the spend, and it waits Pending for midnight."""
    headers = await owner_with_farm(client, email="s01i-outage@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 3
    await _spend_whole_budget(farm_id, dt.date(2027, 4, 14), 3)
    storage = _RecordingStorage(head_failures_remaining=1)
    provider = CountingProvider(name="s01i-outage")
    clock.now = _ist(14, 10)
    async with get_sessionmaker()() as db:
        image = _direct_upload(
            farm_id,
            storage,
            "outage",
            registered_at=clock.now - dt.timedelta(minutes=5),
            photo=_portrait(7),
        )
        db.add(image)
        await db.commit()
        image_id, raw_key = image.id, image.s3_key

    failed = await _cycle(settings, storage, provider)
    assert (failed.claimed, failed.errors) == (1, 1)
    await _failed_at(image_id, clock.now)  # the failure happened at 10:00 IST
    row = (await _rows(farm_id))[image_id]
    assert (row.status, row.screening_attempts, row.normalized_key) == ("ERROR", 1, None)

    clock.now = _ist(14, 10, 59)
    assert (await _cycle(settings, storage, provider)).claimed == 0  # hourly backoff holds

    clock.now = _ist(14, 11, 20)  # past the form's 11:10 purge deadline
    postponed = await run_raw_cleanup_batch(
        get_sessionmaker(), storage, batch_size=10, now=clock.now
    )
    assert postponed.claimed == 0 and raw_key in storage.objects

    retried = await _cycle(settings, storage, provider)
    assert (retried.claimed, retried.retried_errors, retried.budget_deferred) == (1, 1, 1)
    assert provider.calls == 0
    row = (await _rows(farm_id))[image_id]
    assert (row.status, row.error, row.screening_attempts) == ("PENDING", None, 1)
    assert row.next_attempt_at == _ist(15, 0)
    assert row.normalized_key in storage.objects and raw_key not in storage.objects


async def test_a_photo_part_way_through_keeps_error_while_a_fresh_one_in_the_same_cycle_waits(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """The truthful-deferral split is per photo, not per farm or cycle. Crop
    detection on, two goats a photo, budget 3: photo A spends detection and
    the whole-photo gate and its first goat's gate is refused, so it keeps
    that evidence as ERROR (as pre-fix); photo B, refused at its very first
    call in the same cycle, has no evidence of its own and waits Pending
    even though photo A's runs exist. Both resume from their derivatives."""
    headers = await owner_with_farm(client, email="s01i-evidence@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_budget_days(farm_id, dt.date(2027, 4, 14), dt.date(2027, 4, 15))
    settings = _cycle_settings(crop_detection=True)
    settings.screening_daily_call_budget_per_farm = 3
    storage = FakeStorage()
    provider = CountingProvider(
        name="s01i-evidence", detect_boxes=[[0, 0, 500, 1000], [500, 0, 500, 1000]]
    )
    registered = clock.now - dt.timedelta(minutes=5)
    async with get_sessionmaker()() as db:
        first = _direct_upload(farm_id, storage, "a", registered_at=registered, photo=_portrait(8))
        second = _direct_upload(
            farm_id,
            storage,
            "b",
            registered_at=registered + dt.timedelta(seconds=1),
            photo=_portrait(9),
        )
        db.add_all([first, second])
        await db.commit()
        a_id, b_id = first.id, second.id

    summary = await _cycle(settings, storage, provider)
    assert (summary.claimed, summary.budget_deferred) == (2, 2)
    assert provider.calls == 3
    rows = await _rows(farm_id)
    a, b = rows[a_id], rows[b_id]
    assert (a.status, a.error, a.screening_attempts) == ("ERROR", BUDGET_REACHED, 0)
    assert (b.status, b.error, b.screening_attempts) == ("PENDING", None, 0)
    assert b.next_attempt_at == _ist(15, 0)
    assert a.normalized_key in storage.objects and b.normalized_key in storage.objects
    await _failed_at(a_id, clock.now)

    # Next local day (with room for both photos), the ERROR photo's hourly
    # back-off long past: A re-screens only its unfinished goat, B starts
    # from detection; both from the derivatives stored yesterday.
    settings.screening_daily_call_budget_per_farm = 10
    clock.now = _ist(15, 0)
    resumed = await _cycle(settings, storage, provider)
    assert (resumed.claimed, resumed.healthy, resumed.errors) == (2, 2, 0)
    assert provider.calls == 3 + 1 + 4
    rows = await _rows(farm_id)
    assert (rows[a_id].status, rows[b_id].status) == ("HEALTHY", "HEALTHY")
    assert (rows[a_id].normalized_key, rows[b_id].normalized_key) == (
        a.normalized_key,
        b.normalized_key,
    )


async def test_farms_keep_their_own_budget_clock_and_their_fair_share_of_each_cycle(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """Three farms, two photos a cycle. Farm A (Nizamabad) is over budget
    with one fresh upload and four abandoned forms; farm B (Kiritimati,
    UTC+14) is over budget with one fresh upload; farm C has budget and one
    photo. Every farm's fresh photo is claimed within two cycles; A's and
    B's are stored and parked until each farm's own midnight, C's is
    screened and only C's counter moves; A's abandoned forms wait behind
    its fresh photo and end only after their probes, within bounded cycles."""
    owners = [
        await owner_with_farm(client, email=f"s01i-fair-{name}@farm.in", farm_name=name)
        for name in ("Alpha", "Bravo", "Charlie")
    ]
    farm_a, farm_b, farm_c = (int(owner["X-Farm-Id"]) for owner in owners)
    settings = _cycle_settings(max_images_per_cycle=2)
    settings.screening_daily_call_budget_per_farm = 4
    clock.now = _ist(14, 10)  # 04:30 UTC: 18:30 on 14 April at UTC+14
    storage = FakeStorage()
    provider = CountingProvider(name="s01i-fair")
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Farm).where(Farm.id == farm_b).values(timezone="Pacific/Kiritimati")
        )
        for farm_id in (farm_a, farm_b):
            db.add(
                ScreeningDailyBudget(
                    farm_id=farm_id, local_date=dt.date(2027, 4, 14), reserved_calls=4
                )
            )
        abandoned = [
            _direct_upload(
                farm_a,
                storage,
                f"a-abandoned-{i}",
                registered_at=clock.now - dt.timedelta(hours=5),
                photo=None,
            )
            for i in range(4)
        ]
        fresh_a = _direct_upload(
            farm_a,
            storage,
            "a-fresh",
            registered_at=clock.now - dt.timedelta(minutes=2),
            photo=_portrait(10),
        )
        fresh_b = _direct_upload(
            farm_b,
            storage,
            "b-fresh",
            registered_at=clock.now - dt.timedelta(minutes=3),
            photo=_portrait(11),
            timezone="Pacific/Kiritimati",
        )
        fresh_c = _direct_upload(
            farm_c,
            storage,
            "c-fresh",
            registered_at=clock.now - dt.timedelta(minutes=4),
            photo=_portrait(12),
        )
        db.add_all([*abandoned, fresh_a, fresh_b, fresh_c])
        await db.commit()
        abandoned_ids = [image.id for image in abandoned]
        a_id, b_id, c_id = fresh_a.id, fresh_b.id, fresh_c.id

    async def statuses() -> dict[int, ScreeningImage]:
        return {**await _rows(farm_a), **await _rows(farm_b), **await _rows(farm_c)}

    claimed = [(await _cycle(settings, storage, provider)).claimed]
    rows = await statuses()
    assert rows[c_id].status == "HEALTHY"
    assert (rows[a_id].status, rows[a_id].next_attempt_at) == ("PENDING", _ist(15, 0))
    # Farm A's fresh photo went before any of its abandoned forms.
    assert all(rows[i].screening_attempts == 0 for i in abandoned_ids)
    assert {rows[i].status for i in abandoned_ids} == {"PENDING"}

    claimed.append((await _cycle(settings, storage, provider)).claimed)
    rows = await statuses()
    # Kiritimati's 15 April starts at 10:00 UTC on the 14th.
    assert (rows[b_id].status, rows[b_id].error) == ("PENDING", None)
    assert rows[b_id].next_attempt_at == dt.datetime(2027, 4, 14, 10)
    assert rows[b_id].normalized_key in storage.objects

    for _ in range(3):
        claimed.append((await _cycle(settings, storage, provider)).claimed)
    assert claimed == [2, 2, 2, 1, 0]
    rows = await statuses()
    assert [(rows[i].status, rows[i].error) for i in abandoned_ids] == [
        ("SKIPPED", NEVER_ARRIVED)
    ] * 4
    assert provider.calls == 1
    async with get_sessionmaker()() as db:
        counters = {
            (budget.farm_id, budget.local_date): budget.reserved_calls
            for budget in (await db.execute(select(ScreeningDailyBudget))).scalars()
            if budget.farm_id in (farm_a, farm_b, farm_c)
        }
    assert counters == {
        (farm_a, dt.date(2027, 4, 14)): 4,
        (farm_b, dt.date(2027, 4, 14)): 4,
        (farm_c, dt.date(2027, 4, 14)): 1,
    }


async def test_a_reupload_of_a_photo_waiting_for_budget_is_still_screened_next_day(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """A farm on a one-call budget: at 09:00 a pen photo and a sick goat's
    photo are uploaded; the pen photo spends the budget and the goat's photo
    waits for the next local day. At 10:00 a farm hand, seeing it still
    waiting, uploads the very same file again. The goat must be screened the
    next day by one of the two copies.

    Pre-fix the waiting copy (ERROR deferral) kept its content claim, the
    re-upload was never claimed while the farm was over budget, and the
    goat's photo was screened at the next local day. Now the re-upload is
    ingested at once and takes the claim over (the waiting copy becomes
    SKIPPED 'superseded'), so when it resumes the duplicate check must not
    count that superseded, never-screened twin as 'already screened'."""
    headers = await owner_with_farm(client, email="s01i-reupload@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_budget_days(farm_id, dt.date(2027, 4, 14), dt.date(2027, 4, 15))
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 1
    storage = FakeStorage()
    provider = CountingProvider(name="s01i-reupload")
    sick_goat = _portrait(30)
    async with get_sessionmaker()() as db:
        pen = _direct_upload(
            farm_id, storage, "pen", registered_at=_ist(14, 9), photo=_portrait(31)
        )
        first = _direct_upload(
            farm_id,
            storage,
            "sick-goat",
            registered_at=_ist(14, 9) + dt.timedelta(seconds=1),
            photo=sick_goat,
        )
        db.add_all([pen, first])
        await db.commit()
        pen_id, first_id = pen.id, first.id

    clock.now = _ist(14, 9, 5)
    morning = await _cycle(settings, storage, provider)
    assert (morning.claimed, morning.healthy, morning.budget_deferred) == (2, 1, 1)

    async with get_sessionmaker()() as db:
        again = _direct_upload(
            farm_id, storage, "sick-goat-again", registered_at=_ist(14, 10), photo=sick_goat
        )
        db.add(again)
        await db.commit()
        again_id = again.id
    clock.now = _ist(14, 10, 5)
    await _cycle(settings, storage, provider)

    clock.now = _ist(15, 0)
    await _cycle(settings, storage, provider)
    rows = await _rows(farm_id)
    assert rows[pen_id].status == "HEALTHY"
    copies = {
        image_id: (rows[image_id].status, rows[image_id].error) for image_id in (first_id, again_id)
    }
    # The goat's photo was screened, by exactly one of its two copies.
    assert [status for status, _error in copies.values()].count("HEALTHY") == 1, copies
    assert provider.calls == 2


async def test_a_weak_signal_retry_of_an_over_budget_photo_still_gets_it_screened(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    """The walkthrough dialog keeps the photo when its direct POST fails or
    times out (60 s on flaky mobile data) and a retry mints a NEW form for
    the same file. When the first POST had in fact landed, the farm holds
    two registrations of identical bytes. The farm's budget is spent, so the
    worker stores both at once (screening-01) and parks them. Next local day
    the goat's photo must be screened once: not lost as 'superseded' plus a
    'duplicate: identical bytes already screened' that never was."""
    headers = await owner_with_farm(client, email="s01i-weak-signal@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 2
    monkeypatch.setattr(screening_api, "get_settings", lambda: settings)
    await _spend_whole_budget(farm_id, dt.date(2027, 4, 14), 2)
    await _open_budget_days(farm_id, dt.date(2027, 4, 15))
    storage = FakeStorage()
    provider = CountingProvider(name="s01i-weak-signal")
    batch = await client.post("/api/screening/batches", headers=headers)
    assert batch.status_code == 201, batch.text
    image_ids: list[int] = []
    for _attempt in range(2):  # the first POST's response is lost; the retry re-sends
        upload = await client.post(
            "/api/screening/uploads",
            json={
                "batch_id": int(batch.json()["id"]),
                "bucket": "RECOVERY",
                "file_name": "photo.jpg",
                "content_type": "image/jpeg",
                "file_size": 4096,
            },
            headers=headers,
        )
        assert upload.status_code == 201, upload.text
        image_ids.append(int(upload.json()["image_id"]))
    sick_goat = _portrait(40)
    async with get_sessionmaker()() as db:
        for offset, image_id in enumerate(image_ids):
            row = await db.get(ScreeningImage, image_id)
            assert row is not None and row.upload_token is not None
            registered = _ist(14, 14) + dt.timedelta(seconds=offset)
            shift = registered - row.created_at
            row.created_at = registered
            row.updated_at = registered
            row.raw_cleanup_after += shift
            row.raw_cleanup_next_attempt_at = row.raw_cleanup_after
            storage.objects[row.s3_key] = sick_goat
            storage.content_types[row.s3_key] = "image/jpeg"
            storage.metadata[row.s3_key] = {"screening-token": row.upload_token}
        await db.commit()

    clock.now = _ist(14, 14, 5)
    parked = await _cycle(settings, storage, provider)
    assert parked.claimed == 2 and provider.calls == 0

    clock.now = _ist(15, 0)
    await _cycle(settings, storage, provider)
    rows = await _rows(farm_id)
    copies = {image_id: (rows[image_id].status, rows[image_id].error) for image_id in image_ids}
    assert [status for status, _error in copies.values()].count("HEALTHY") == 1, copies
    assert provider.calls == 1


async def test_a_flagged_goat_held_by_the_budget_stays_flagged_after_an_identical_reupload(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """Crop detection on, budget four calls: at 09:00 a pen photo's first
    goat is flagged (gate + skin specialist: ORF-like lesions) and the
    budget stops the second goat, so the photo waits as ERROR with that
    finding. At 10:00 the same file is uploaded again on the same
    over-budget day. Next local day the photo must reach the Flagged view.

    Pre-fix the re-upload was never claimed while over budget, the waiting
    photo resumed at midnight and ended FLAGGED. Now the re-upload is stored
    at once and supersedes the waiting photo, finding and all."""
    headers = await owner_with_farm(client, email="s01i-flagged-reupload@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_budget_days(farm_id, dt.date(2027, 4, 14), dt.date(2027, 4, 15))
    settings = _cycle_settings(crop_detection=True)
    settings.screening_daily_call_budget_per_farm = 4
    storage = FakeStorage()
    # Two wide goat boxes on a portrait pen photo: the whole frame screens
    # healthy, each wide crop is flagged with a mouth lesion.
    provider = CountingProvider(
        name="s01i-flagged", detect_boxes=[[0, 0, 1000, 300], [0, 600, 1000, 400]]
    )
    pen_photo = _portrait(50)
    async with get_sessionmaker()() as db:
        first = _direct_upload(farm_id, storage, "pen", registered_at=_ist(14, 9), photo=pen_photo)
        db.add(first)
        await db.commit()
        first_id = first.id

    clock.now = _ist(14, 9, 5)
    morning = await _cycle(settings, storage, provider)
    assert (morning.claimed, morning.budget_deferred) == (1, 1)
    row = (await _rows(farm_id))[first_id]
    assert (row.status, row.error) == ("ERROR", BUDGET_REACHED)
    async with get_sessionmaker()() as db:
        pending_findings = await db.scalar(
            select(func.count())
            .select_from(ScreeningFinding)
            .join(ScreeningRun, ScreeningRun.id == ScreeningFinding.run_id)
            .where(
                ScreeningRun.image_id == first_id,
                ScreeningFinding.status == "PENDING_REVIEW",
            )
        )
    assert pending_findings  # the first goat's lesion already awaits the vet
    await _failed_at(first_id, clock.now)

    async with get_sessionmaker()() as db:
        again = _direct_upload(
            farm_id, storage, "pen-again", registered_at=_ist(14, 10), photo=pen_photo
        )
        db.add(again)
        await db.commit()
    clock.now = _ist(14, 10, 5)
    await _cycle(settings, storage, provider)

    clock.now = _ist(15, 0)
    await _cycle(settings, storage, provider)
    flagged = await client.get(
        "/api/screening/images", params={"status": "FLAGGED"}, headers=headers
    )
    assert flagged.status_code == 200, flagged.text
    rows = await _rows(farm_id)
    assert flagged.json()["total"] == 1, {
        image_id: (row.status, row.error) for image_id, row in rows.items()
    }


async def test_a_hundred_photo_morning_on_the_default_budget_loses_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    """The fix plan's wave-7 proof, at the finding's own numbers: default
    worker settings (400 calls a farm-local day, 50 photos a cycle, crop
    detection on) and a 100-photo morning walkthrough of five-goat pens, 7
    calls each (detection, whole-photo gate, five goat gates). The real
    worker loop screens 57 photos back to back; the 58th has its detection
    done when the budget runs out and waits as ERROR with that evidence; the
    other 42 are stored and wait Pending. The 10:20 raw cleanup purges only
    raw keys. At midnight the loop screens all 43 waiting photos from their
    stored derivatives: nothing was lost and every photo is Healthy."""
    headers = await owner_with_farm(client, email="s01i-hundred@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_budget_days(farm_id, dt.date(2027, 4, 14), dt.date(2027, 4, 15))
    settings = _worker_settings(cap=400, per_cycle=50, crop_detection=True)
    storage = FakeStorage()
    goats = [[x, 0, 200, 1000] for x in range(0, 1000, 200)]
    provider = CountingProvider(name="s01i-hundred", detect_boxes=goats)
    async with get_sessionmaker()() as db:
        photos = [
            _direct_upload(
                farm_id,
                storage,
                f"pen-{index:03d}",
                registered_at=_ist(14, 9),
                photo=_jpeg_bytes(300, 600 + index),
            )
            for index in range(100)
        ]
        db.add_all(photos)
        await db.commit()
        ids = [photo.id for photo in photos]

    clock.now = _ist(14, 9, 5)
    claimed, waits = await _run_worker_loop_until_it_rests(monkeypatch, settings, storage, provider)
    assert claimed == [50, 50, 0]
    assert waits == [worker.BACKLOG_CONTINUE_SECONDS] * 2 + [300]
    assert provider.calls == 400
    rows = await _rows(farm_id)
    statuses = [rows[image_id].status for image_id in ids]
    assert statuses == ["HEALTHY"] * 57 + ["ERROR"] + ["PENDING"] * 42
    assert rows[ids[57]].error == BUDGET_REACHED
    assert all(rows[image_id].next_attempt_at == _ist(15, 0) for image_id in ids[58:])
    assert all(rows[image_id].screening_attempts == 0 for image_id in ids[57:])
    assert all(rows[image_id].normalized_key in storage.objects for image_id in ids)
    assert not any(rows[image_id].s3_key in storage.objects for image_id in ids)
    await _failed_at(ids[57], clock.now)

    purge = await run_raw_cleanup_batch(
        get_sessionmaker(), storage, batch_size=100, now=_ist(14, 10, 20)
    )
    assert (purge.claimed, purge.completed, purge.failed) == (100, 100, 0)

    clock.now = _ist(15, 0)
    claimed, waits = await _run_worker_loop_until_it_rests(monkeypatch, settings, storage, provider)
    assert (claimed, waits) == ([43], [300])
    rows = await _rows(farm_id)
    assert [rows[image_id].status for image_id in ids] == ["HEALTHY"] * 100
    # The 58th photo's detection is run again on resume (no crops existed
    # yet), so each of the 43 costs its full seven calls.
    assert provider.calls == 400 + 43 * 7
    assert [row for row in await _report() if row["farm_id"] == farm_id] == []


# ---------------------------------------------------------------------------
# Round 2: identical copies of one photo after the duplicate-duty repair
# ---------------------------------------------------------------------------
#
# The repair makes the farm's content claim, with its owner's own evidence,
# decide which copy of identical photo bytes is screened. A copy skipped as
# 'waiting to be screened' stores no derivative of its own and its raw upload
# is purged at its form deadline, so the photo is screened only if the copy
# holding the claim really is. These scenarios aim at that promise.

DUPLICATE_WAITING = "duplicate: identical bytes are waiting to be screened for this farm"
SUPERSEDED = "superseded by a newer upload of identical bytes"
DERIVATIVE_CORRUPT = "normalized screening derivative failed its integrity check"


async def _cycle_at(
    clock: _Clock,
    instant: dt.datetime,
    farm_id: int,
    settings: ScreeningRuntimeSettings,
    storage: FakeStorage,
    provider: CountingProvider,
) -> CycleSummary:
    """One worker cycle at ``instant`` (naive UTC).

    Every row of the farm that the cycle wrote gets its back-off clock
    (``updated_at``) stamped with ``instant``: the ORM stamps the wall clock,
    which must never decide when a pinned scenario's row is retried.
    """
    clock.now = instant
    before = {image_id: row.updated_at for image_id, row in (await _rows(farm_id)).items()}
    summary = await _cycle(settings, storage, provider)
    for image_id, row in (await _rows(farm_id)).items():
        if before.get(image_id) != row.updated_at:
            await _failed_at(image_id, instant)
    return summary


async def _add(*images: ScreeningImage) -> list[int]:
    async with get_sessionmaker()() as db:
        db.add_all(images)
        await db.commit()
        return [image.id for image in images]


def _endings(rows: dict[int, ScreeningImage], *ids: int) -> dict[int, tuple[str, str | None]]:
    return {image_id: (rows[image_id].status, rows[image_id].error) for image_id in ids}


async def test_a_reupload_during_a_long_provider_outage_never_disappears_silently(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """The farm's only AI provider is down from 09:00 until 13:30 IST. A sick
    goat's photo uploaded at 09:00 fails its 09:05, 10:06, 11:07 and 12:08
    attempts and shows Error. At 12:30 a farm hand uploads the same file again
    from the phone's gallery; the first copy's fifth and last attempt (13:09)
    still falls inside the outage. Whatever happens to the two copies, the
    goat's photo must not vanish silently: either a copy is screened once the
    provider is back, or the copy holding the farm's claim stays visible as
    Error, and no copy claims the bytes were screened.

    Pre-fix the re-upload took the claim over, failed in the outage, and on
    its 13:40 retry skipped itself as a duplicate of the copy it had
    superseded: both copies ended Skipped, one saying 'already screened', and
    nothing told the farm. With the repair the re-upload waits on the
    failing copy; once that copy's last attempt fails, neither copy is
    screened, but the failure stays visible as that copy's Error (the plan's
    accepted risk R2)."""
    headers = await owner_with_farm(client, email="s01i-long-outage@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_budget_days(farm_id, dt.date(2027, 4, 14))
    settings = _cycle_settings()
    storage = FakeStorage()
    provider = CountingProvider(name="s01i-long-outage", fail=True)
    goat = _portrait(60)
    (first_id,) = await _add(
        _direct_upload(farm_id, storage, "goat", registered_at=_ist(14, 9), photo=goat)
    )
    for instant in (_ist(14, 9, 5), _ist(14, 10, 6), _ist(14, 11, 7), _ist(14, 12, 8)):
        await _cycle_at(clock, instant, farm_id, settings, storage, provider)
    failing = (await _rows(farm_id))[first_id]
    assert (failing.status, failing.screening_attempts) == ("ERROR", 4)

    (again_id,) = await _add(
        _direct_upload(farm_id, storage, "goat-again", registered_at=_ist(14, 12, 30), photo=goat)
    )
    await _cycle_at(clock, _ist(14, 12, 35), farm_id, settings, storage, provider)
    await _cycle_at(clock, _ist(14, 13, 9), farm_id, settings, storage, provider)
    provider.fail = False  # 13:30: the provider answers again
    for instant in (_ist(14, 13, 40), _ist(14, 14, 41), _ist(14, 15, 42)):
        await _cycle_at(clock, instant, farm_id, settings, storage, provider)

    rows = await _rows(farm_id)
    copies = _endings(rows, first_id, again_id)
    statuses = [status for status, _error in copies.values()]
    owner = await _claim_owner_of(farm_id, rows[first_id].sha256)
    assert statuses.count("HEALTHY") == 1 or (
        owner is not None and rows[owner].status == "ERROR"
    ), copies
    await _assert_duplicate_endings_truthful(farm_id)


async def test_a_reupload_during_a_short_outage_waits_and_the_first_copy_is_screened(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """The plan's accepted trade-off (R2), on its common path: the provider is
    down from 09:00 to 10:30. The goat's photo fails at 09:05; the same file
    uploaded again at 09:30 waits for it; the first copy's 10:36 retry screens
    the goat. Exactly one copy is screened, no copy is billed twice, nothing
    is mislabelled and the never-arrived report stays empty."""
    headers = await owner_with_farm(client, email="s01i-short-outage@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_budget_days(farm_id, dt.date(2027, 4, 14))
    settings = _cycle_settings()
    storage = FakeStorage()
    provider = CountingProvider(name="s01i-short-outage", fail=True)
    goat = _portrait(61)
    (first_id,) = await _add(
        _direct_upload(farm_id, storage, "goat", registered_at=_ist(14, 9), photo=goat)
    )
    await _cycle_at(clock, _ist(14, 9, 5), farm_id, settings, storage, provider)
    (again_id,) = await _add(
        _direct_upload(farm_id, storage, "goat-again", registered_at=_ist(14, 9, 30), photo=goat)
    )
    calls_before = provider.calls
    await _cycle_at(clock, _ist(14, 9, 35), farm_id, settings, storage, provider)
    rows = await _rows(farm_id)
    assert _endings(rows, again_id) == {again_id: ("SKIPPED", DUPLICATE_WAITING)}
    assert rows[again_id].normalized_key is None and provider.calls == calls_before
    assert rows[first_id].status == "ERROR"
    assert await _claim_owner_of(farm_id, rows[first_id].sha256) == first_id

    provider.fail = False
    await _cycle_at(clock, _ist(14, 10, 36), farm_id, settings, storage, provider)
    rows = await _rows(farm_id)
    assert _endings(rows, first_id, again_id) == {
        first_id: ("HEALTHY", None),
        again_id: ("SKIPPED", DUPLICATE_WAITING),
    }
    assert provider.calls == calls_before + 1
    assert [row for row in await _report() if row["farm_id"] == farm_id] == []
    await _assert_duplicate_endings_truthful(farm_id)


async def test_two_workers_skip_two_reuploads_of_a_waiting_photo_without_touching_it(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """Two worker processes share the database. A sick goat's photo waits for
    the farm's budget; two identical copies (a re-upload and the dialog's
    retry) are claimed one by each worker in the same instant. Both copies
    wait on the stored photo, which neither worker touches: it keeps its
    claim, its Pending state and its midnight slot, no worker blocks the
    other for good, and the goat is screened once at midnight."""
    headers = await owner_with_farm(client, email="s01i-two-workers@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_budget_days(farm_id, dt.date(2027, 4, 14), dt.date(2027, 4, 15))
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 1
    storage = FakeStorage()
    provider = CountingProvider(name="s01i-two-workers")
    goat = _portrait(70)
    _pen_id, first_id = await _add(
        _direct_upload(farm_id, storage, "pen", registered_at=_ist(14, 9), photo=_portrait(71)),
        _direct_upload(
            farm_id,
            storage,
            "goat",
            registered_at=_ist(14, 9) + dt.timedelta(seconds=1),
            photo=goat,
        ),
    )
    clock.now = _ist(14, 9, 5)
    morning = await _cycle(settings, storage, provider)
    assert (morning.healthy, morning.budget_deferred) == (1, 1)
    waiting = (await _rows(farm_id))[first_id]
    assert (waiting.status, waiting.next_attempt_at) == ("PENDING", _ist(15, 0))

    copy_ids = await _add(
        *(
            _direct_upload(farm_id, storage, f"goat-{n}", registered_at=_ist(14, 10), photo=goat)
            for n in range(2)
        )
    )
    one_each = _cycle_settings(max_images_per_cycle=1)
    one_each.screening_daily_call_budget_per_farm = 1
    # Both workers are alive. The ORM stamps a claimed row's lease with the
    # wall clock, which is months before this scenario's pinned April day;
    # a stale horizon longer than that gap keeps the peer from mistaking the
    # other worker's live claim for a crashed one.
    one_each.screening_stale_processing_after_seconds = 10 * 366 * 86_400
    clock.now = _ist(14, 10, 5)
    summaries = await asyncio.wait_for(
        asyncio.gather(_cycle(one_each, storage, provider), _cycle(one_each, storage, provider)),
        timeout=30,
    )
    assert sorted(summary.claimed for summary in summaries) == [1, 1]
    rows = await _rows(farm_id)
    assert _endings(rows, *copy_ids) == dict.fromkeys(copy_ids, ("SKIPPED", DUPLICATE_WAITING))
    kept = rows[first_id]
    assert (kept.status, kept.error, kept.next_attempt_at, kept.screening_attempts) == (
        "PENDING",
        None,
        _ist(15, 0),
        waiting.screening_attempts,
    )
    assert await _claim_owner_of(farm_id, waiting.sha256) == first_id
    assert provider.calls == 1

    clock.now = _ist(15, 0)
    await _cycle(settings, storage, provider)
    rows = await _rows(farm_id)
    assert rows[first_id].status == "HEALTHY"
    assert provider.calls == 2
    await _assert_duplicate_endings_truthful(farm_id)


async def test_a_reupload_that_takes_over_a_stuck_copy_on_a_spent_day_waits_and_is_screened(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """The farm's budget is spent for the day. At 09:00 a goat's photo is
    stored but its raw upload cannot be deleted (a storage blip), so it stops
    as Error before any provider call. At 10:00 the farm hand uploads the
    same file again: it takes the stuck copy's claim over (audit L-4), is
    stored, and waits for the next local midnight. A third copy at 11:00
    waits on it. The 11:30 raw cleanup purges both leftover raw uploads,
    EXIF and all, but never the waiting derivative; quiet cycles until
    midnight touch nothing; at midnight the goat is screened once."""
    headers = await owner_with_farm(client, email="s01i-takeover-waits@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 2
    await _spend_whole_budget(farm_id, dt.date(2027, 4, 14), 2)
    await _open_budget_days(farm_id, dt.date(2027, 4, 15))
    storage = _RecordingStorage(delete_failures_remaining=1)
    provider = CountingProvider(name="s01i-takeover-waits")
    goat = _portrait(80)
    (stuck_id,) = await _add(
        _direct_upload(farm_id, storage, "goat", registered_at=_ist(14, 9), photo=goat)
    )
    await _cycle_at(clock, _ist(14, 9, 5), farm_id, settings, storage, provider)
    stuck = (await _rows(farm_id))[stuck_id]
    assert stuck.status == "ERROR" and stuck.normalized_key is not None
    assert stuck.s3_key in storage.objects  # the failed delete left the raw upload

    (taker_id,) = await _add(
        _direct_upload(farm_id, storage, "goat-again", registered_at=_ist(14, 10), photo=goat)
    )
    await _cycle_at(clock, _ist(14, 10, 5), farm_id, settings, storage, provider)
    rows = await _rows(farm_id)
    assert _endings(rows, stuck_id) == {stuck_id: ("SKIPPED", SUPERSEDED)}
    taker = rows[taker_id]
    assert (taker.status, taker.error, taker.next_attempt_at) == ("PENDING", None, _ist(15, 0))
    assert taker.normalized_key is not None and taker.normalized_key in storage.objects
    assert await _claim_owner_of(farm_id, taker.sha256) == taker_id

    (third_id,) = await _add(
        _direct_upload(farm_id, storage, "goat-third", registered_at=_ist(14, 11), photo=goat)
    )
    await _cycle_at(clock, _ist(14, 11, 5), farm_id, settings, storage, provider)
    rows = await _rows(farm_id)
    assert _endings(rows, third_id) == {third_id: ("SKIPPED", DUPLICATE_WAITING)}

    purge = await run_raw_cleanup_batch(
        get_sessionmaker(), storage, batch_size=25, now=_ist(14, 12, 30)
    )
    assert purge.failed == 0
    assert stuck.s3_key not in storage.objects
    assert rows[third_id].s3_key not in storage.objects
    assert taker.normalized_key in storage.objects

    probes = len(storage.head_probes)
    for instant in (_ist(14, 15), _ist(14, 20), _ist(14, 23, 59)):
        quiet = await _cycle_at(clock, instant, farm_id, settings, storage, provider)
        assert quiet.claimed == 0
    assert len(storage.head_probes) == probes and provider.calls == 0

    await _cycle_at(clock, _ist(15, 0), farm_id, settings, storage, provider)
    rows = await _rows(farm_id)
    assert _endings(rows, stuck_id, taker_id, third_id) == {
        stuck_id: ("SKIPPED", SUPERSEDED),
        taker_id: ("HEALTHY", None),
        third_id: ("SKIPPED", DUPLICATE_WAITING),
    }
    assert provider.calls == 1
    assert [row for row in await _report() if row["farm_id"] == farm_id] == []
    await _assert_duplicate_endings_truthful(farm_id)


async def test_a_dialog_retry_whose_first_post_lands_late_waits_on_the_copy_stored_first(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """Weak signal, the other order: the walkthrough's first POST was slow and
    only lands at 14:07, after the retry's bytes (14:00) were stored and
    parked by the spent budget at 14:05. The late first registration is
    probed again five minutes later, finds its bytes, and waits on the
    stored copy; at midnight the goat is screened once from that copy."""
    headers = await owner_with_farm(client, email="s01i-late-first-post@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 2
    await _spend_whole_budget(farm_id, dt.date(2027, 4, 14), 2)
    await _open_budget_days(farm_id, dt.date(2027, 4, 15))
    storage = FakeStorage()
    provider = CountingProvider(name="s01i-late-first-post")
    goat = _portrait(90)
    slow = _direct_upload(farm_id, storage, "first-post", registered_at=_ist(14, 14), photo=None)
    retry = _direct_upload(
        farm_id,
        storage,
        "retry-post",
        registered_at=_ist(14, 14) + dt.timedelta(seconds=1),
        photo=goat,
    )
    slow_id, retry_id = await _add(slow, retry)
    await _cycle_at(clock, _ist(14, 14, 5), farm_id, settings, storage, provider)
    rows = await _rows(farm_id)
    assert (rows[slow_id].status, rows[slow_id].screening_attempts) == ("PENDING", 0)
    assert rows[slow_id].next_attempt_at == _ist(14, 14, 10)
    assert (rows[retry_id].status, rows[retry_id].next_attempt_at) == ("PENDING", _ist(15, 0))

    storage.objects[slow.s3_key] = goat  # 14:07: the first POST lands after all
    await _cycle_at(clock, _ist(14, 14, 12), farm_id, settings, storage, provider)
    rows = await _rows(farm_id)
    assert _endings(rows, slow_id) == {slow_id: ("SKIPPED", DUPLICATE_WAITING)}
    assert rows[slow_id].sha256 == rows[retry_id].sha256

    await _cycle_at(clock, _ist(15, 0), farm_id, settings, storage, provider)
    rows = await _rows(farm_id)
    assert _endings(rows, slow_id, retry_id) == {
        slow_id: ("SKIPPED", DUPLICATE_WAITING),
        retry_id: ("HEALTHY", None),
    }
    assert provider.calls == 1
    await _assert_duplicate_endings_truthful(farm_id)


async def test_a_waiting_photo_with_a_corrupt_derivative_hands_its_duty_to_the_next_upload(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """The plan's risk R1: a photo stored while the budget was spent has its
    derivative damaged in storage before midnight. At midnight it fails its
    integrity check before any provider call and shows Error, holding no
    run. The next identical upload, at 09:00, takes its claim over and is
    screened; it is not told the bytes are still waiting."""
    headers = await owner_with_farm(client, email="s01i-corrupt-derivative@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 2
    await _spend_whole_budget(farm_id, dt.date(2027, 4, 14), 2)
    await _open_budget_days(farm_id, dt.date(2027, 4, 15))
    storage = FakeStorage()
    provider = CountingProvider(name="s01i-corrupt-derivative")
    goat = _portrait(95)
    (first_id,) = await _add(
        _direct_upload(farm_id, storage, "goat", registered_at=_ist(14, 9), photo=goat)
    )
    await _cycle_at(clock, _ist(14, 9, 5), farm_id, settings, storage, provider)
    first = (await _rows(farm_id))[first_id]
    assert first.status == "PENDING" and first.normalized_key is not None
    storage.objects[first.normalized_key] = b"\xff\xd8 bytes damaged in storage"

    await _cycle_at(clock, _ist(15, 0), farm_id, settings, storage, provider)
    first = (await _rows(farm_id))[first_id]
    assert (first.status, first.error) == ("ERROR", DERIVATIVE_CORRUPT)
    assert provider.calls == 0

    (again_id,) = await _add(
        _direct_upload(farm_id, storage, "goat-again", registered_at=_ist(15, 9), photo=goat)
    )
    await _cycle_at(clock, _ist(15, 9, 5), farm_id, settings, storage, provider)
    rows = await _rows(farm_id)
    assert _endings(rows, first_id, again_id) == {
        first_id: ("SKIPPED", SUPERSEDED),
        again_id: ("HEALTHY", None),
    }
    assert provider.calls == 1
    assert await _claim_owner_of(farm_id, rows[again_id].sha256) == again_id
    await _assert_duplicate_endings_truthful(farm_id)


@dataclass
class _ClockedOutageProvider(CountingProvider):
    """Healthy-answering provider that fails while the pinned clock is inside
    one of its outage windows (naive UTC, start inclusive, end exclusive)."""

    clock: _Clock | None = None
    outages: tuple[tuple[dt.datetime, dt.datetime], ...] = ()

    async def complete(self, image_jpeg: bytes, system_prompt: str) -> ProviderAnswer:
        now = self.clock.now if self.clock is not None else None
        self.fail = now is not None and any(start <= now < end for start, end in self.outages)
        return await super().complete(image_jpeg, system_prompt)


@dataclass(frozen=True)
class _Registration:
    """One walkthrough form for photo ``label``: minted at ``registered_at``;
    its bytes land ``lands_after`` later, or never (``None``)."""

    label: str
    registered_at: dt.datetime
    lands_after: dt.timedelta | None


def _soak_plan(
    seed: int,
) -> tuple[list[_Registration], tuple[tuple[dt.datetime, dt.datetime], ...]]:
    """A seeded two-day farm: three goats' photos, each sent one to three
    times (gallery re-uploads, the dialog's retry after a lost response, a
    slow first POST), one abandoned walkthrough slot, and two provider
    outages of one to three hours on the first two days."""
    rng = Random(seed)
    registrations: list[_Registration] = []
    for label in ("goat-a", "goat-b", "goat-c"):
        for _copy in range(rng.randint(1, 3)):
            registered = _ist(14, 9) + dt.timedelta(minutes=rng.randrange(0, 9 * 60, 5))
            delay = dt.timedelta(minutes=rng.choice((0, 0, 0, 3, 12, 40)))
            registrations.append(_Registration(label, registered, delay))
    registrations.append(_Registration("abandoned-slot", _ist(14, 11), None))
    outages = []
    for day in (14, 15):
        start = _ist(day, 8) + dt.timedelta(minutes=rng.randrange(0, 12 * 60, 15))
        outages.append((start, start + dt.timedelta(minutes=rng.choice((60, 120, 180)))))
    return sorted(registrations, key=lambda reg: reg.registered_at), tuple(outages)


@pytest.mark.parametrize("seed", [7, 2027, 4242, 90210])
async def test_seeded_days_of_copies_outages_and_a_tight_budget_screen_each_goat_once(
    client: httpx.AsyncClient, clock: _Clock, seed: int
) -> None:
    """Two seeded farm days on a three-call budget with crop detection off
    (one call per healthy photo): copies of three goats' photos arrive at
    random times, some bytes land late, the provider has two outages, the
    worker runs every 15 minutes and the API's raw cleanup every hour. On the
    third morning, with the provider healthy and fresh budget:

    * no goat's photo is screened twice (at most one copy holds a result);
    * every goat's photo is screened, unless the copy holding the farm's claim
      shows Error (a visible failure, never a silent one);
    * no copy says 'already screened' without a screened twin, no finding
      sits on a Skipped photo, and no digest ends all Skipped with a
      duplicate verdict (INV-7);
    * only the abandoned slot is reported 'never arrived'."""
    registrations, outages = _soak_plan(seed)
    headers = await owner_with_farm(client, email=f"s01i-soak-{seed}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_budget_days(farm_id, *(dt.date(2027, 4, day) for day in (14, 15, 16)))
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 3
    storage = FakeStorage()
    provider = _ClockedOutageProvider(name=f"s01i-soak-{seed}", clock=clock, outages=outages)
    photos = {
        label: _portrait(100 + index) for index, label in enumerate(("goat-a", "goat-b", "goat-c"))
    }
    ids_by_label: dict[str, list[int]] = {}
    landing: dict[str, tuple[dt.datetime, bytes]] = {}
    pending = list(registrations)
    tick = _ist(14, 9)
    while tick <= _ist(16, 3):
        while pending and pending[0].registered_at <= tick:
            reg = pending.pop(0)
            name = f"{reg.label}-{reg.registered_at:%H%M}-{len(ids_by_label.get(reg.label, []))}"
            photo = photos.get(reg.label)
            lands_now = reg.lands_after == dt.timedelta(0) and photo is not None
            row = _direct_upload(
                farm_id,
                storage,
                name,
                registered_at=reg.registered_at,
                photo=photo if lands_now else None,
            )
            (image_id,) = await _add(row)
            ids_by_label.setdefault(reg.label, []).append(image_id)
            if photo is not None and reg.lands_after is not None and not lands_now:
                landing[row.s3_key] = (reg.registered_at + reg.lands_after, photo)
        for key, (lands_at, photo) in list(landing.items()):
            if lands_at <= tick:
                storage.objects[key] = photo
                del landing[key]
        if tick.minute == 30:
            cleanup = await run_raw_cleanup_batch(
                get_sessionmaker(), storage, batch_size=25, now=tick
            )
            assert cleanup.failed == 0
        await _cycle_at(clock, tick, farm_id, settings, storage, provider)
        tick += dt.timedelta(minutes=15)

    rows = await _rows(farm_id)
    endings = {label: _endings(rows, *ids) for label, ids in ids_by_label.items()}
    for label in ("goat-a", "goat-b", "goat-c"):
        copies = [rows[image_id] for image_id in ids_by_label[label]]
        results = [row for row in copies if row.status in ("HEALTHY", "UNASSESSABLE", "FLAGGED")]
        assert len(results) <= 1, (seed, label, endings)
        if not results:
            digests = {row.sha256 for row in copies if row.sha256 is not None}
            owners = [await _claim_owner_of(farm_id, digest) for digest in digests]
            assert any(owner is not None and rows[owner].status == "ERROR" for owner in owners), (
                seed,
                label,
                outages,
                endings,
            )
    abandoned = rows[ids_by_label["abandoned-slot"][0]]
    assert (abandoned.status, abandoned.error) == ("SKIPPED", NEVER_ARRIVED)
    reported = [row for row in await _report() if row["farm_id"] == farm_id]
    assert [row["image_ids"] for row in reported] == [[abandoned.id]], (seed, endings)
    await _assert_duplicate_endings_truthful(farm_id)


@dataclass
class _FlakyStorage(FakeStorage):
    """FakeStorage whose permanent deletes and derivative uploads fail now and
    then (a seeded storage blip), like a farm's mobile-data-era S3 endpoint."""

    blips: Random | None = None
    delete_blip_rate: float = 0.0
    upload_blip_rate: float = 0.0

    def delete_permanently(self, keys: Sequence[str]) -> None:
        if self.blips is not None and self.blips.random() < self.delete_blip_rate:
            raise ScreeningStorageError("seeded delete blip")
        super().delete_permanently(keys)

    def upload(self, key: str, data: bytes, content_type: str) -> None:
        if self.blips is not None and self.blips.random() < self.upload_blip_rate:
            raise ScreeningStorageError("seeded upload blip")
        super().upload(key, data, content_type)


# Two goats per pen photo: the top goat's wide crop is flagged (ORF-like lip
# lesions: gate plus skin specialist), the lower one screens healthy.
_TWO_GOATS = [[0, 0, 1000, 300], [0, 600, 1000, 400]]


@pytest.mark.parametrize("seed", [1, 20, 68, 81, 2027, 4242])
async def test_seeded_days_of_flagged_pens_copies_outages_and_storage_blips(
    client: httpx.AsyncClient, clock: _Clock, seed: int
) -> None:
    """Crop detection on, a seeded tight budget (3 to 9 calls a day against
    five calls per pen photo), up to two provider outages of one to six hours
    a day, seeded storage blips on deletes and derivative uploads, and one to
    four copies of each of four pen photos (gallery re-uploads, the dialog's
    retry, slow or never-landing POSTs) over two farm days. The worker runs
    every 30 minutes and the API's raw cleanup every hour; from the third day
    storage is steady, and on the fourth the budget is raised so every
    waiting photo drains. Then, for every pen photo:

    * at most one copy holds a result, and every finding (each goat flagged
      at most once) sits on that one copy;
    * a photo with a landed copy is screened, or the copy holding the farm's
      claim shows Error (a visible failure, never a silent one);
    * no 'already screened' without a screened twin, no finding on a Skipped
      copy, no digest ends all Skipped with a duplicate verdict (INV-7);
    * the never-arrived report lists only copies whose bytes never landed."""
    rng = Random(seed)
    headers = await owner_with_farm(client, email=f"s01i-flagged-soak-{seed}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_budget_days(farm_id, *(dt.date(2027, 4, day) for day in (14, 15, 16, 17, 18)))
    settings = _cycle_settings(crop_detection=True)
    settings.screening_daily_call_budget_per_farm = rng.choice((3, 5, 7, 9))
    storage = _FlakyStorage(
        blips=Random(seed * 31),
        delete_blip_rate=rng.choice((0.0, 0.1, 0.3)),
        upload_blip_rate=rng.choice((0.0, 0.1, 0.25)),
    )
    outages: list[tuple[dt.datetime, dt.datetime]] = []
    for day in (14, 15):
        for _outage in range(rng.randint(0, 2)):
            start = _ist(day, 6) + dt.timedelta(minutes=rng.randrange(0, 16 * 60, 30))
            length = dt.timedelta(minutes=rng.choice((60, 120, 240, 360)))
            outages.append((start, start + length))
    provider = _ClockedOutageProvider(
        name=f"s01i-fsoak-{seed}", clock=clock, outages=tuple(outages), detect_boxes=_TWO_GOATS
    )
    labels = ("pen-a", "pen-b", "pen-c", "pen-d")
    photos = {label: _jpeg_bytes(500, 1350 + 3 * index) for index, label in enumerate(labels)}
    plan: list[tuple[dt.datetime, str, dt.timedelta | None]] = []
    for label in labels:
        for _copy in range(rng.randint(1, 4)):
            day = rng.choice((14, 14, 14, 15))
            registered = _ist(day, 8) + dt.timedelta(minutes=rng.randrange(0, 12 * 60, 5))
            minutes = rng.choice((0, 0, 0, 3, 12, 40, None))
            lag = None if minutes is None else dt.timedelta(minutes=minutes)
            plan.append((registered, label, lag))
    plan.append((_ist(14, 11), "abandoned-slot", None))
    plan.sort(key=lambda entry: entry[0])
    ids_by_label: dict[str, list[int]] = {}
    never_landed: set[int] = set()
    landing: dict[str, tuple[dt.datetime, bytes]] = {}
    tick = _ist(14, 8)
    while tick <= _ist(18, 3):
        if tick == _ist(16, 0):
            storage.delete_blip_rate = storage.upload_blip_rate = 0.0
        if tick == _ist(17, 0):
            settings.screening_daily_call_budget_per_farm = 500
        while plan and plan[0][0] <= tick:
            registered, label, lands_after = plan.pop(0)
            photo = photos.get(label)
            lands_now = photo is not None and lands_after == dt.timedelta(0)
            copy_index = len(ids_by_label.get(label, []))
            row = _direct_upload(
                farm_id,
                storage,
                f"{label}-{registered:%d%H%M}-{copy_index}",
                registered_at=registered,
                photo=photo if lands_now else None,
            )
            (image_id,) = await _add(row)
            ids_by_label.setdefault(label, []).append(image_id)
            if photo is not None and lands_after is not None and not lands_now:
                landing[row.s3_key] = (registered + lands_after, photo)
            elif photo is None or lands_after is None:
                never_landed.add(image_id)
        for key, (lands_at, photo) in list(landing.items()):
            if lands_at <= tick:
                storage.objects[key] = photo
                del landing[key]
        if tick.minute == 0:
            await run_raw_cleanup_batch(get_sessionmaker(), storage, batch_size=25, now=tick)
        await _cycle_at(clock, tick, farm_id, settings, storage, provider)
        tick += dt.timedelta(minutes=30)

    rows = await _rows(farm_id)
    endings = {label: _endings(rows, *image_ids) for label, image_ids in ids_by_label.items()}
    context = (seed, outages, endings)
    async with get_sessionmaker()() as db:
        findings = (
            await db.execute(
                select(ScreeningRun.image_id, ScreeningCrop.crop_index)
                .select_from(ScreeningFinding)
                .join(ScreeningRun, ScreeningRun.id == ScreeningFinding.run_id)
                .outerjoin(ScreeningCrop, ScreeningCrop.id == ScreeningFinding.crop_id)
                .where(ScreeningFinding.farm_id == farm_id)
            )
        ).all()
    for label in labels:
        copies = [rows[image_id] for image_id in ids_by_label[label]]
        results = [row for row in copies if row.status in ("HEALTHY", "UNASSESSABLE", "FLAGGED")]
        assert len(results) <= 1, (label, context)
        copy_ids = {row.id for row in copies}
        holders = {image_id for image_id, _crop in findings if image_id in copy_ids}
        assert len(holders) <= 1, (label, holders, context)
        per_goat = Counter(crop for image_id, crop in findings if image_id in copy_ids)
        assert all(count == 1 for count in per_goat.values()), (label, per_goat, context)
        landed = [row for row in copies if row.id not in never_landed]
        if landed and not results:
            digests = {row.sha256 for row in copies if row.sha256 is not None}
            owners = [await _claim_owner_of(farm_id, digest) for digest in digests]
            assert any(owner is not None and rows[owner].status == "ERROR" for owner in owners), (
                label,
                context,
            )
    reported = {
        image_id
        for row in await _report()
        if row["farm_id"] == farm_id
        for image_id in row["image_ids"]
    }
    assert reported <= never_landed, (reported - never_landed, context)
    await _assert_duplicate_endings_truthful(farm_id)


@dataclass
class _FirstCallOutage(CountingProvider):
    """CountingProvider whose very first call hits a provider outage."""

    async def complete(self, image_jpeg: bytes, system_prompt: str) -> ProviderAnswer:
        if self.calls == 0:
            self.calls += 1
            raise ProviderError(f"{self.name} outage on its first call")
        return await super().complete(image_jpeg, system_prompt)


async def test_a_reupload_behind_a_copy_whose_derivative_vanished_never_disappears_silently(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """The plan's risk R1, end to end: a goat's photo fails its 09:05 gate in a
    brief outage (it now holds a failed run), and its stored derivative is
    then deleted out of band (a lifecycle rule on the wrong prefix). The same
    file uploaded again at 09:30 waits on it while it retries hourly against
    a missing derivative until its attempts run out. Whatever the copies end
    as, the photo never disappears silently: a copy is screened, or the copy
    holding the farm's claim stays visible as Error; and no copy claims the
    bytes were screened. Pre-fix the 09:30 re-upload took the claim over and
    was screened at once; with the repair it waits on the copy that can no
    longer be screened, and the goat is screened only by a later upload, made
    after that copy's attempts ran out (the plan's accepted risk R1)."""
    headers = await owner_with_farm(client, email="s01i-vanished-derivative@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_budget_days(farm_id, dt.date(2027, 4, 14))
    settings = _cycle_settings()
    storage = FakeStorage()
    provider = _FirstCallOutage(name="s01i-vanished-derivative")
    goat = _portrait(97)
    (first_id,) = await _add(
        _direct_upload(farm_id, storage, "goat", registered_at=_ist(14, 9), photo=goat)
    )
    await _cycle_at(clock, _ist(14, 9, 5), farm_id, settings, storage, provider)
    first = (await _rows(farm_id))[first_id]
    assert first.status == "ERROR" and first.normalized_key is not None
    del storage.objects[first.normalized_key]

    (again_id,) = await _add(
        _direct_upload(farm_id, storage, "goat-again", registered_at=_ist(14, 9, 30), photo=goat)
    )
    for instant in (
        _ist(14, 9, 35),
        _ist(14, 10, 6),
        _ist(14, 11, 7),
        _ist(14, 12, 8),
        _ist(14, 13, 9),
        _ist(14, 14, 10),
    ):
        await _cycle_at(clock, instant, farm_id, settings, storage, provider)
    rows = await _rows(farm_id)
    copies = _endings(rows, first_id, again_id)
    owner = await _claim_owner_of(farm_id, rows[first_id].sha256)
    assert [status for status, _error in copies.values()].count("HEALTHY") == 1 or (
        owner is not None and rows[owner].status == "ERROR"
    ), copies
    await _assert_duplicate_endings_truthful(farm_id)


async def test_a_budget_raise_screens_new_photos_at_once_while_waiting_ones_keep_their_slot(
    client: httpx.AsyncClient, clock: _Clock
) -> None:
    """docs/screening.md: 'A raised budget (the worker reads it when it starts)
    applies to new photos at once; photos already waiting are screened at the
    next local midnight', and uploading a waiting photo again does not get it
    screened sooner. A one-call farm spends its budget on a pen photo at
    09:05 and a sick goat's photo waits. At 11:00 the owner raises the budget
    to ten calls and restarts the worker: a new photo is screened at 11:05,
    the waiting goat keeps its midnight slot, and the same goat file uploaded
    again at 11:00 is skipped as waiting, not screened ahead of it."""
    headers = await owner_with_farm(client, email="s01i-budget-raise@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _open_budget_days(farm_id, dt.date(2027, 4, 14), dt.date(2027, 4, 15))
    settings = _cycle_settings()
    settings.screening_daily_call_budget_per_farm = 1
    storage = FakeStorage()
    provider = CountingProvider(name="s01i-budget-raise")
    goat = _portrait(98)
    pen_id, goat_id = await _add(
        _direct_upload(farm_id, storage, "pen", registered_at=_ist(14, 9), photo=_portrait(99)),
        _direct_upload(
            farm_id,
            storage,
            "goat",
            registered_at=_ist(14, 9) + dt.timedelta(seconds=1),
            photo=goat,
        ),
    )
    await _cycle_at(clock, _ist(14, 9, 5), farm_id, settings, storage, provider)
    assert (await _rows(farm_id))[goat_id].next_attempt_at == _ist(15, 0)

    settings.screening_daily_call_budget_per_farm = 10
    fresh_id, again_id = await _add(
        _direct_upload(
            farm_id, storage, "fresh-pen", registered_at=_ist(14, 11), photo=_portrait(100)
        ),
        _direct_upload(farm_id, storage, "goat-again", registered_at=_ist(14, 11), photo=goat),
    )
    await _cycle_at(clock, _ist(14, 11, 5), farm_id, settings, storage, provider)
    rows = await _rows(farm_id)
    assert _endings(rows, pen_id, fresh_id, goat_id, again_id) == {
        pen_id: ("HEALTHY", None),
        fresh_id: ("HEALTHY", None),
        goat_id: ("PENDING", None),
        again_id: ("SKIPPED", DUPLICATE_WAITING),
    }
    assert rows[goat_id].next_attempt_at == _ist(15, 0)
    assert provider.calls == 2

    await _cycle_at(clock, _ist(15, 0), farm_id, settings, storage, provider)
    rows = await _rows(farm_id)
    assert _endings(rows, goat_id, again_id) == {
        goat_id: ("HEALTHY", None),
        again_id: ("SKIPPED", DUPLICATE_WAITING),
    }
    assert provider.calls == 3
    await _assert_duplicate_endings_truthful(farm_id)
