"""medicine-fu-01: correcting a recheck and voiding records (test matrix T39,
T40).

A wrong recheck is voided by the owner (or the rechecker on the same farm
day), with a reason, keeping the old result in tick_check_audit, which the
database keeps append-only. The treatment record and its hold are never
touched. Voiding health records (hfu-09) voids a tick check whose marked
goat's row, or every acaricide row of its entry, is voided; its pending
recheck, re-treat and buy duties close, a prescription review with no record
left lacking its prescription closes, and the farm's tick drug follows.
"""

from datetime import date, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError

from app.db import get_sessionmaker
from app.models import HealthEvent, Task, TickCheck, TickCheckAudit
from app.services.cadence import ECTOPARASITE_CHECK_ROUND_KEY
from app.utils import today

from .conftest import owner_with_farm
from .medicine_fu_01_helpers import (
    CYPERMETHRIN,
    board,
    counted,
    counted_pen,
    farm_checks,
    farm_tasks,
    goats,
    pen_record,
    recheck,
)
from .medicine_register_helpers import days_ago, make_goat, record
from .role_change_helpers import worker

TREATED = 6


async def _failed_pen(
    client: httpx.AsyncClient, owner: dict[str, str], prefix: str, bucket: str
) -> tuple[int, list[int], list[dict[str, Any]]]:
    farm_id = int(owner["X-Farm-Id"])
    ids = await goats(client, owner, prefix, 4, bucket=bucket)
    rows = (
        await pen_record(
            client,
            owner,
            ids,
            bucket=bucket,
            type="TREATMENT",
            product_name=CYPERMETHRIN,
            route="TOPICAL",
            date=days_ago(TREATED),
            tick_check=counted(ids, [10, 10, 10, 10]),
        )
    ).json()
    check_id = (await farm_checks(farm_id))[-1].id
    resp = await recheck(
        client, owner, check_id, [(a, 2) for a in ids], failure_confirmed=True, application_ok=True
    )
    assert resp.json()["result"] == "FAILED"
    return check_id, ids, rows


async def _void_recheck(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    check_id: int,
    body: dict[str, object],
    *,
    key: str | None = None,
) -> httpx.Response:
    return await client.post(
        f"/api/health/tick-checks/{check_id}/recheck/void",
        json=body,
        headers={**headers, "Idempotency-Key": key or f"t-{uuid4()}"},
    )


async def _drug(client: httpx.AsyncClient, owner: dict[str, str]) -> str:
    drug: str = (await client.get("/api/health/medicines", headers=owner)).json()["tick_drug"][
        "drug"
    ]
    return drug


# ---------------------------------------------------------------------------
# T39: the owner's correction of a recheck
# ---------------------------------------------------------------------------
async def test_t39_the_owner_voids_a_failed_recheck(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    check_id, _ids, rows = await _failed_pen(client, owner, "TV-39", "FOUNDATION")
    assert await _drug(client, owner) == "AMITRAZ"
    voided = await _void_recheck(client, owner, check_id, {"reason": "Counted the wrong pen"})
    assert voided.status_code == 200, voided.text
    body = voided.json()
    assert body["result"] is None and body["counted_on"] is None
    assert len(body["audit"]) == 1
    assert body["audit"][0]["old_values"]["result"] == "FAILED"
    assert body["audit"][0]["reason"] == "Counted the wrong pen"
    assert await _drug(client, owner) == "PYRETHROID"
    for key in ("tick_retreat", "buy_tick_drug"):
        (duty,) = await farm_tasks(farm_id, key)
        assert duty.status == "SKIPPED", key
    async with get_sessionmaker()() as db:
        holds = (
            await db.execute(
                select(HealthEvent.withdrawal_until).where(
                    HealthEvent.id.in_([r["id"] for r in rows])
                )
            )
        ).scalars()
        # The treatment records keep the hold they were saved with.
        assert set(holds) == {date.fromisoformat(str(row["withdrawal_until"])) for row in rows}
        audit = (await db.execute(select(TickCheckAudit))).scalar_one()
        assert audit.action == "VOID_RECHECK"
        with pytest.raises(DBAPIError):
            await db.execute(update(TickCheckAudit).values(reason="changed"))
        await db.rollback()


async def test_t39_a_replacement_is_judged_at_once(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    check_id, ids, _rows = await _failed_pen(client, owner, "TV-39R", "FOUNDATION")
    replaced = await _void_recheck(
        client,
        owner,
        check_id,
        {
            "reason": "Typed 2 for 0",
            "replacement": {
                "goats": [
                    {"animal_id": a, "ticks": t} for a, t in zip(ids, [1, 1, 1, 0], strict=True)
                ]
            },
        },
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["result"] == "WORKED"
    assert await _drug(client, owner) == "PYRETHROID"


async def test_t39_who_may_void_and_what(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    vet = await worker(client, owner, "VET", "tv39-vet@example.com")
    ids, _ = await counted_pen(client, owner, "TV-39V", treated=days_ago(TREATED))
    check_id = (await farm_checks(farm_id))[-1].id
    await recheck(
        client,
        vet,
        check_id,
        [(animal_id, 2) for animal_id in ids],
        failure_confirmed=True,
        application_ok=True,
    )
    manager = await worker(client, owner, "MANAGER", "tv39-mgr@example.com")
    assert (await _void_recheck(client, manager, check_id, {"reason": "x"})).status_code == 403
    async with get_sessionmaker()() as db:
        await db.execute(
            update(TickCheck)
            .where(TickCheck.id == check_id)
            .values(rechecked_at=TickCheck.rechecked_at - timedelta(days=1))
        )
        await db.commit()
    assert (await _void_recheck(client, vet, check_id, {"reason": "x"})).status_code == 403
    async with get_sessionmaker()() as db:
        await db.execute(
            update(TickCheck)
            .where(TickCheck.id == check_id)
            .values(rechecked_at=TickCheck.rechecked_at + timedelta(days=1))
        )
        await db.commit()
    first = await _void_recheck(client, vet, check_id, {"reason": "Wrong goat"}, key="tv39-replay")
    again = await _void_recheck(client, vet, check_id, {"reason": "Wrong goat"}, key="tv39-replay")
    assert first.status_code == again.status_code == 200
    assert first.json() == again.json()
    plain = await goats(client, owner, "TV-39N", 3, bucket="RESTING")
    await pen_record(
        client,
        owner,
        plain,
        bucket="RESTING",
        type="TREATMENT",
        product_name=CYPERMETHRIN,
        route="TOPICAL",
        date=days_ago(TREATED),
        tick_check={"answer": "NOT_COUNTED"},
    )
    uncounted = (await farm_checks(farm_id))[-1].id
    await recheck(client, owner, uncounted, [(a, 0) for a in plain])
    assert (await _void_recheck(client, owner, uncounted, {"reason": "x"})).status_code == 409


# ---------------------------------------------------------------------------
# T40: voiding records voids their tick checks
# ---------------------------------------------------------------------------
async def _void(
    client: httpx.AsyncClient, owner: dict[str, str], event_id: int, scope: str = "entry"
) -> httpx.Response:
    return await client.post(
        f"/api/health/events/{event_id}/void",
        json={"reason": "Wrong pen", "scope": scope, "lift_withdrawal_acknowledged": True},
        headers=owner,
    )


async def test_t40_a_void_entry_voids_its_pending_check(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    _ids, first = await counted_pen(client, owner, "TV-40A", treated=days_ago(2))
    resp = await _void(client, owner, int(first["id"]))
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["tick_checks_voided"]) == 1
    (check,) = await farm_checks(farm_id)
    assert check.voided_at is not None
    (duty,) = await farm_tasks(farm_id, "tick_recheck")
    assert duty.status == "SKIPPED"
    assert resp.json()["tick_duties_closed"] == [duty.id]


async def test_t40_voiding_the_only_failure_reverts_the_drug_and_the_title(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        db.add(
            Task(
                farm_id=farm_id,
                title="External parasite check (October 2027) — base",
                title_key=ECTOPARASITE_CHECK_ROUND_KEY,
                title_args={"month": "October", "year": 2027, "due_date": today().isoformat()},
                due_date=today(),
                category="SPRAYING",
                auto_generated=True,
            )
        )
        await db.commit()
    check_id, _ids, rows = await _failed_pen(client, owner, "TV-40B", "FOUNDATION")
    shown = {item["title_key"]: item for item in await board(client, owner)}
    assert shown[ECTOPARASITE_CHECK_ROUND_KEY]["title_args"]["acaricide"] == "AMITRAZ"
    preview = await client.post(
        f"/api/health/events/{rows[0]['id']}/void-preview", json={"scope": "entry"}, headers=owner
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["tick_checks_voided"] == [check_id]
    assert preview.json()["tick_drug_before"] == "AMITRAZ"
    assert preview.json()["tick_drug_after"] == "PYRETHROID"
    assert len(preview.json()["tick_duties_closed"]) == 2
    assert await _drug(client, owner) == "AMITRAZ"
    resp = await _void(client, owner, int(rows[0]["id"]))
    assert resp.status_code == 200, resp.text
    assert await _drug(client, owner) == "PYRETHROID"
    for key in ("tick_retreat", "buy_tick_drug"):
        (duty,) = await farm_tasks(farm_id, key)
        assert duty.status == "SKIPPED"
    shown = {item["title_key"]: item for item in await board(client, owner)}
    assert "acaricide" not in shown[ECTOPARASITE_CHECK_ROUND_KEY]["title_args"]


async def test_t40_an_unmarked_row_leaves_the_check_and_a_marked_row_voids_it(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await goats(client, owner, "TV-40C", 6)
    rows = (
        await pen_record(
            client,
            owner,
            ids,
            type="TREATMENT",
            product_name=CYPERMETHRIN,
            route="TOPICAL",
            date=days_ago(2),
            tick_check=counted(ids[:5], [5, 5, 5, 5, 5]),
        )
    ).json()
    by_animal = {row["animal_id"]: row for row in rows}
    unmarked = await _void(client, owner, int(by_animal[ids[5]]["id"]), scope="event")
    assert unmarked.status_code == 200, unmarked.text
    assert unmarked.json()["tick_checks_voided"] == []
    assert (await farm_checks(farm_id))[0].voided_at is None
    marked = await _void(client, owner, int(by_animal[ids[0]]["id"]), scope="event")
    assert marked.json()["tick_checks_voided"] == [(await farm_checks(farm_id))[0].id]


async def test_t40_voiding_the_last_missing_row_closes_the_review(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = (await make_goat(client, owner, "TV-40E"))["id"]
    (row,) = (
        await record(
            client,
            owner,
            animal_id=goat,
            type="TREATMENT",
            product_name="Oxytetracycline LA",
            prescription_missing=True,
        )
    ).json()
    resp = await _void(client, owner, int(row["id"]), scope="event")
    assert resp.status_code == 200, resp.text
    (review,) = await farm_tasks(farm_id, "prescription_review")
    assert review.status == "SKIPPED"
    assert resp.json()["prescription_reviews_closed"] == [review.id]


def test_t40_the_void_census_covers_the_new_reads() -> None:
    from .test_health_void_readers import (
        _python_files,
        census,
        test_u01_every_health_record_reader_is_live_or_a_declared_history_read,
    )

    test_u01_every_health_record_reader_is_live_or_a_declared_history_read()
    _findings, readers, _builders = census(list(_python_files()))
    for expected in (
        "app.services.tick_checks._recent_acaricide_animals",
        "app.services.tick_checks._retreated",
        "app.services.tick_checks.pickable_goats",
        "app.services.tick_checks.void_entry_tick_checks",
        "app.services.health_void._close_moot_prescription_reviews",
    ):
        assert expected in readers, expected
