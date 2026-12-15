"""screening-01: the read-only report of photos that ended unscreened.

backend/scripts/report_screening_never_arrived.sql is handed to operators so
the owner learns which pens to photograph again: before the fix, uploads the
worker had not ingested within 75 minutes were labelled 'never arrived' and
their bytes deleted. These tests run the shipped file verbatim inside a READ
ONLY transaction (PostgreSQL rejects any write there) and check its grouping.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text

from app.db import get_sessionmaker
from app.models import Farm, ScreeningBatch, ScreeningImage
from app.services.screening import pipeline
from app.utils import utcnow

from .conftest import owner_with_farm

REPORT = Path(__file__).resolve().parents[1] / "scripts" / "report_screening_never_arrived.sql"
# The exact texts the worker writes, so the rows these tests seed are the rows
# it really produces (test_the_report_matches_the_pipelines_verdict_texts).
NEVER_ARRIVED = pipeline.UPLOAD_NEVER_ARRIVED
REMOVED = pipeline.PHOTO_REMOVED_BEFORE_SCREENING


async def _report() -> list[dict[str, Any]]:
    sql = REPORT.read_text(encoding="utf-8")
    async with get_sessionmaker()() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        connection = await db.connection()
        rows = (await connection.exec_driver_sql(sql)).mappings().all()
        await db.rollback()
    return [dict(row) for row in rows]


def _photo(
    farm_id: int,
    name: str,
    *,
    day: dt.date,
    bucket: str | None,
    status: str = "SKIPPED",
    error: str | None = NEVER_ARRIVED,
    batch_id: int | None = None,
    tombstoned: bool = False,
) -> ScreeningImage:
    return ScreeningImage(
        farm_id=farm_id,
        bucket=bucket,
        batch_id=batch_id,
        s3_bucket="goat-photos",
        s3_key=f"raw/{farm_id}/{day.isoformat()}/{bucket or 'NONE'}/{name}.jpg",
        captured_date=day,
        status=status,
        error=error,
        retention_tombstoned_at=utcnow() if tombstoned else None,
    )


async def test_report_lists_unscreened_photos_per_farm_date_and_pen(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="never-arrived-report@farm.in")
    other = await owner_with_farm(client, email="never-arrived-other@farm.in", farm_name="Beta")
    farm_id, other_id = int(owner["X-Farm-Id"]), int(other["X-Farm-Id"])
    morning = dt.date(2026, 11, 20)
    later = dt.date(2026, 11, 22)
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        walkthrough = ScreeningBatch(farm_id=farm_id, created_by_id=farm.owner_id)
        db.add(walkthrough)
        await db.flush()
        db.add_all(
            [
                # The busy morning: two Breeding-pen photos lost to the old sweep.
                _photo(farm_id, "b1", day=morning, bucket="BREEDING", batch_id=walkthrough.id),
                _photo(farm_id, "b2", day=morning, bucket="BREEDING", batch_id=walkthrough.id),
                _photo(
                    farm_id,
                    "k1",
                    day=morning,
                    bucket="FEMALE_KIDS",
                    error=REMOVED,
                    batch_id=walkthrough.id,
                ),
                _photo(farm_id, "d1", day=later, bucket="DELIVERY"),
                _photo(farm_id, "legacy", day=later, bucket=None),
                # Not listed: screened, skipped for another reason, already
                # fenced by retention, or a different farm's own rows.
                _photo(farm_id, "ok", day=morning, bucket="BREEDING", status="HEALTHY", error=None),
                _photo(
                    farm_id,
                    "dup",
                    day=morning,
                    bucket="BREEDING",
                    error="duplicate: identical bytes already screened for this farm",
                ),
                _photo(farm_id, "gone", day=morning, bucket="BREEDING", tombstoned=True),
                _photo(other_id, "o1", day=later, bucket="QUARANTINE"),
            ]
        )
        await db.commit()
        breeding_ids = sorted(
            image.id
            for image in (
                await db.execute(
                    text(
                        "SELECT id FROM screening_images WHERE s3_key LIKE :pattern "
                        "AND retention_tombstoned_at IS NULL"
                    ),
                    {"pattern": f"raw/{farm_id}/{morning.isoformat()}/BREEDING/b%"},
                )
            ).all()
        )

    rows = await _report()
    mine = [
        (row["photo_date"], row["pen"], row["reason"], row["photos"], row["walkthrough_ids"])
        for row in rows
        if row["farm_id"] == farm_id
    ]
    # Newest photo date first; within a date, pens in code order, a row with
    # no pen last.
    assert mine == [
        (later, "DELIVERY", "never arrived", 1, []),
        (later, "(no pen recorded)", "never arrived", 1, []),
        (morning, "BREEDING", "never arrived", 2, [walkthrough.id]),
        (morning, "FEMALE_KIDS", "removed before screening", 1, [walkthrough.id]),
    ]
    breeding = next(row for row in rows if row["farm_id"] == farm_id and row["pen"] == "BREEDING")
    assert breeding["image_ids"] == breeding_ids
    assert breeding["farm_name"] == "Alpha Farm"
    assert [(row["farm_id"], row["pen"]) for row in rows if row["farm_id"] == other_id] == [
        (other_id, "QUARANTINE")
    ]


async def test_report_is_empty_when_nothing_was_lost(client: httpx.AsyncClient) -> None:
    await owner_with_farm(client, email="never-arrived-none@farm.in")
    assert await _report() == []


def test_the_report_matches_the_pipelines_verdict_texts() -> None:
    """The report selects rows by the exact texts the worker writes. A reworded
    pipeline verdict would otherwise drop every lost photo from the report
    without any error, and the owner would never learn which pens to
    photograph again."""
    sql = REPORT.read_text(encoding="utf-8")
    for verdict in (pipeline.UPLOAD_NEVER_ARRIVED, pipeline.PHOTO_REMOVED_BEFORE_SCREENING):
        assert "'" not in verdict
        assert f"'{verdict}'" in sql
