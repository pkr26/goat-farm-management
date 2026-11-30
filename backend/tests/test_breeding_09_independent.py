"""breeding-09 (fe-livestock-7), independent tester: the wire contract the
breeding register reads for a service with no herd buck.

The register, the mobile cards and the ultrasound dialog decide who sired a
record from buck_id, buck_tag, method and semen_sire_name alone. A legacy AI
service (buck_id NULL) must therefore reach the client with buck_id and
buck_tag both null, its method and its semen sire name intact, alongside the
farm's natural covers, and must stay scoped to its own farm. Its ultrasound
result, which the register's dialog submits, must still save without
inventing a herd buck.

New AI writes are refused by the service, so the legacy rows are written
directly, the way the 2026-08-31..09-08 window stored them.
"""

from datetime import timedelta
from typing import Any

import httpx

from app.db import get_sessionmaker
from app.models import BreedingRecord
from app.utils import today

from .conftest import owner_with_farm
from .test_finance_extended import make_breeding, make_buck, make_doe


async def _legacy_ai_row(
    farm_id: int,
    doe_id: int,
    *,
    method: str,
    semen_sire_name: str | None,
    days_ago: int,
    buck_id: int | None = None,
) -> int:
    service = today() - timedelta(days=days_ago)
    async with get_sessionmaker()() as db:
        record = BreedingRecord(
            farm_id=farm_id,
            doe_id=doe_id,
            buck_id=buck_id,
            method=method,
            semen_sire_name=semen_sire_name,
            breeding_date=service,
            ultrasound_date=service + timedelta(days=32),
            outcome="PENDING",
        )
        db.add(record)
        await db.commit()
        return record.id


def _by_id(records: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    return {int(row["id"]): row for row in records}


async def test_legacy_ai_rows_reach_the_register_without_a_herd_buck(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="breeding09-register@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    named_doe = await make_doe(client, owner, tag="B09-DOE-A")
    unnamed_doe = await make_doe(client, owner, tag="B09-DOE-B")
    herd_doe = await make_doe(client, owner, tag="B09-DOE-C")
    buck = await make_buck(client, owner, tag="B09-BUCK")
    natural = await make_breeding(client, owner, herd_doe["id"], buck["id"])
    named_id = await _legacy_ai_row(
        farm_id, named_doe["id"], method="AI", semen_sire_name="Boer straw 114", days_ago=40
    )
    unnamed_id = await _legacy_ai_row(
        farm_id, unnamed_doe["id"], method="AI_SEXED", semen_sire_name=None, days_ago=41
    )

    response = await client.get("/api/breeding", headers=owner)
    assert response.status_code == 200, response.text
    rows = _by_id(response.json()["records"])
    assert set(rows) == {int(natural["id"]), named_id, unnamed_id}

    named = rows[named_id]
    assert named["buck_id"] is None
    assert named["buck_tag"] is None
    assert named["method"] == "AI"
    assert named["semen_sire_name"] == "Boer straw 114"
    assert named["doe_tag"] == "B09-DOE-A"

    unnamed = rows[unnamed_id]
    assert unnamed["buck_id"] is None
    assert unnamed["buck_tag"] is None
    assert unnamed["method"] == "AI_SEXED"
    assert unnamed["semen_sire_name"] is None

    # The farm's own cover keeps its herd buck, and nothing leaks across rows.
    herd = rows[int(natural["id"])]
    assert herd["buck_id"] == buck["id"]
    assert herd["buck_tag"] == "B09-BUCK"
    assert herd["method"] == "NATURAL"
    assert herd["semen_sire_name"] is None

    # The deep-linked dialog reads the same shape from the detail route.
    detail = await client.get(f"/api/breeding/{named_id}", headers=owner)
    assert detail.status_code == 200, detail.text
    assert detail.json() == named


async def test_a_legacy_ai_record_is_invisible_to_another_farm(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="breeding09-home@farm.in")
    doe = await make_doe(client, owner, tag="B09-HOME")
    record_id = await _legacy_ai_row(
        int(owner["X-Farm-Id"]),
        doe["id"],
        method="AI",
        semen_sire_name="Boer straw 114",
        days_ago=40,
    )
    other = await owner_with_farm(client, email="breeding09-other@farm.in", farm_name="Beta")

    detail = await client.get(f"/api/breeding/{record_id}", headers=other)
    assert detail.status_code == 404, detail.text
    listing = await client.get("/api/breeding", headers=other)
    assert listing.status_code == 200, listing.text
    assert listing.json()["records"] == []
    assert "Boer straw 114" not in listing.text


async def test_the_register_dialog_saves_a_legacy_ai_result_without_inventing_a_buck(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="breeding09-scan@farm.in")
    doe = await make_doe(client, owner, tag="B09-SCAN")
    record_id = await _legacy_ai_row(
        int(owner["X-Farm-Id"]),
        doe["id"],
        method="AI",
        semen_sire_name="Boer straw 114",
        days_ago=40,
    )

    # What the ultrasound dialog posts for a negative result on today.
    saved = await client.post(
        f"/api/breeding/{record_id}/ultrasound",
        json={"pregnant": False, "date": today().isoformat(), "kid_count": None},
        headers=owner,
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["outcome"] == "FAILED"
    assert body["buck_id"] is None
    assert body["buck_tag"] is None
    assert body["method"] == "AI"
    assert body["semen_sire_name"] == "Boer straw 114"

    async with get_sessionmaker()() as db:
        stored = await db.get(BreedingRecord, record_id)
        assert stored is not None
        assert stored.buck_id is None
        assert stored.semen_sire_name == "Boer straw 114"
