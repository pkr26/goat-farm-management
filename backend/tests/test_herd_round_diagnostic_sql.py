"""The health-01 pre-deploy diagnostic predicts exactly what the sweep re-creates.

backend/scripts/diagnose_suppressed_herd_rounds.sql is handed to operators to
run (read-only) before the release: it lists herd rounds that the old
year-in-title dedupe suppressed and that the first post-release sweep will
create. These tests run the shipped file verbatim — only its ``now()`` anchor
is pinned — inside a READ ONLY transaction, then compare its prediction with
what ``ensure_cadence_tasks`` actually materializes.
"""

from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.db import get_sessionmaker
from app.models import TaskStatus

from .conftest import owner_with_farm
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    farm_tasks,
    freeze_business_date,
    make_animal,
    run_ensure,
    seed_history_task,
    seed_purchase_batch,
)
from .type_helpers import json_int

DIAGNOSTIC = Path(__file__).resolve().parents[1] / "scripts" / "diagnose_suppressed_herd_rounds.sql"
NOW_ANCHOR = "SELECT now() AS as_of"


async def _diagnose(as_of_utc: str, farm_id: int) -> list[dict[str, Any]]:
    sql = DIAGNOSTIC.read_text(encoding="utf-8")
    assert sql.count(NOW_ANCHOR) == 1, "the diagnostic's clock anchor moved"
    pinned = sql.replace(NOW_ANCHOR, f"SELECT TIMESTAMPTZ '{as_of_utc}' AS as_of")
    async with get_sessionmaker()() as db:
        # Proves the shipped statement never writes: PostgreSQL rejects any
        # write inside a READ ONLY transaction.
        await db.execute(text("SET TRANSACTION READ ONLY"))
        connection = await db.connection()
        rows = (await connection.exec_driver_sql(pinned)).mappings().all()
        await db.rollback()
    return [dict(row) for row in rows if row["farm_id"] == farm_id]


async def test_diagnostic_lists_masked_rounds_and_matches_the_sweep(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client, email="diagnostic-rounds@farm.in")
    doe = await make_animal(client, headers, "NZB-2026-014")
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    await age_animal_introduction(farm_id, date(2026, 1, 1))
    batch_id = await seed_purchase_batch(farm_id, date(2026, 6, 1))
    # Masks the September FMD round under the old rule (doe tag).
    await seed_history_task(
        farm_id,
        category="VACCINE",
        title="Pre-kidding ET+TT vaccine: NZB-2026-014",
        due_date=date(2026, 9, 20),
        status=TaskStatus.PENDING.value,
        animal_id=json_int(doe["id"]),
        title_key="pre_kidding_vaccine",
    )
    # Would mask the June deworming round (batch id in a quarantine title);
    # health-08-worm-checks: the June worm check is issued in June only, so
    # neither the diagnostic nor the September sweep has a June round.
    await seed_history_task(
        farm_id,
        category="DEWORMING",
        title="[Batch #2026] Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC",
        due_date=date(2026, 6, 4),
        purchase_batch_id=batch_id,
        title_key="quarantine_deworm",
    )
    # Masks the May ET+HS round (the herd's own PPR round names the year).
    await seed_history_task(
        farm_id,
        category="VACCINE",
        title="PPR annual vaccination round (2026) — all animals",
        due_date=date(2026, 5, 12),
        title_key="ppr_vaccination_round",
        title_args={"year": 2026, "due_date": "2026-05-12"},
    )
    # A legacy key-less herd row still stands for March: not reported.
    await seed_history_task(
        farm_id,
        category="VACCINE",
        title="FMD prior operator round March 2026",
        due_date=date(2026, 3, 20),
    )

    as_of = "2026-09-01 00:30:00+00"  # 06:00 IST on 1 September
    predicted = await _diagnose(as_of, farm_id)
    assert [
        (row["series"], row["occurrence"], row["due_date_after_deploy"], row["appears_as"])
        for row in predicted
    ] == [
        ("et_hs_premonsoon_round", "May 2026", date(2026, 5, 31), "overdue"),
        ("fmd_vaccination_round", "September 2026", date(2026, 9, 1), "due today"),
    ]
    assert predicted[1]["masking_titles"] == "Pre-kidding ET+TT vaccine: NZB-2026-014"
    assert len(predicted[0]["masking_task_ids"]) == 1

    freeze_business_date(monkeypatch, date(2026, 9, 1))
    await run_ensure(farm_id)
    created = {
        (task.title_key, f"{task.title_args['month']} {task.title_args['year']}"): task.due_date
        for task in await farm_tasks(farm_id)
        if task.animal_id is None
        and task.purchase_batch_id is None
        and task.title_key is not None
        and "month" in task.title_args
    }
    for row in predicted:
        assert created[(row["series"], row["occurrence"])] == row["due_date_after_deploy"]
    assert ("fmd_vaccination_round", "March 2026") not in created
    assert ("deworming_round", "June 2026") not in created

    # After the sweep nothing is left to report.
    assert await _diagnose(as_of, farm_id) == []


async def test_diagnostic_ignores_farms_without_active_animals(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client, email="diagnostic-empty@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await seed_history_task(
        farm_id,
        category="VACCINE",
        title="PPR annual vaccination round (2026) — all animals",
        due_date=date(2026, 9, 3),
        title_key="ppr_vaccination_round",
    )
    assert await _diagnose("2026-09-10 06:00:00+00", farm_id) == []
