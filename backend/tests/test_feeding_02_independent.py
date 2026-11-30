"""feeding-02, independent verification (be-feeding-purchases-2, fe-operations-1).

Written without the implementer's reasoning, from the findings' failure
scenarios and the plan's Tests/Proof section:

- a farm setting FIXES the per-head kg of a bucket's adult lines (segments
  ALL and FEMALE, weighed or not), the BREEDING buck line is setting +
  supplement once, creep lines never read it, and the automatic amount a
  line reports is exactly what the plan gives without the setting;
- POST /api/feeding/settings is attributed, writes a history row only on a
  real change (at stored gram precision), and DELETE
  /api/feeding/settings/{bucket} resets to automatic, per farm, under
  feeding.manage;
- concurrent writers keep the history chain consistent;
- migration c5e7a9b1d3f4 archives every legacy override as LEGACY_RESET and
  clears it, offers it back on the plan, touches nothing else, and its
  downgrade restores only what the farm has not acted on since.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_engine, get_sessionmaker
from app.models import (
    Animal,
    AnimalSource,
    AnimalStatus,
    BucketFeedSetting,
    BucketFeedSettingHistory,
    Farm,
    WeightRecord,
)
from app.services import clear_daily_kg_per_head, feeding_plan, set_daily_kg_per_head
from app.utils import today

from .conftest import owner_with_farm
from .test_feeding_extended import worker_headers
from .type_helpers import JsonObject, json_int, json_objects

MIGRATION = "c5e7a9b1d3f4_bucket_ration_attribution.py"
SUPPLEMENT_KG = 0.5


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _animal(
    farm_id: int,
    tag: str,
    *,
    bucket: str,
    sex: str = "F",
    dob_days: int | None = 800,
    dam_id: int | None = None,
) -> Animal:
    return Animal(
        farm_id=farm_id,
        tag_number=tag,
        breed="Osmanabadi",
        sex=sex,
        source=AnimalSource.BORN.value,
        current_bucket=bucket,
        status=AnimalStatus.ACTIVE.value,
        dam_id=dam_id,
        date_of_birth=today() - timedelta(days=dob_days) if dob_days is not None else None,
        cull_candidate=False,
        movement_restricted=False,
        suspected_scheduled_disease=False,
    )


async def _add_animals(
    farm_id: int, specs: list[tuple[str, str, str, int | None, float | None]]
) -> dict[str, int]:
    """(tag, bucket, sex, dob_days, weight_kg) -> persisted ids by tag."""
    ids: dict[str, int] = {}
    async with get_sessionmaker()() as db:
        for tag, bucket, sex, dob_days, weight in specs:
            animal = _animal(farm_id, tag, bucket=bucket, sex=sex, dob_days=dob_days)
            db.add(animal)
            await db.flush()
            ids[tag] = animal.id
            if weight is not None:
                db.add(
                    WeightRecord(
                        farm_id=farm_id, animal_id=animal.id, date=today(), weight_kg=weight
                    )
                )
        await db.commit()
    return ids


async def _add_kids(farm_id: int, dam_id: int, ages: list[int]) -> None:
    async with get_sessionmaker()() as db:
        for index, age in enumerate(ages):
            db.add(
                _animal(
                    farm_id,
                    f"KID-{dam_id}-{index}-{age}",
                    bucket="RECOVERY",
                    dob_days=age,
                    dam_id=dam_id,
                )
            )
        await db.commit()


async def _lines(client: httpx.AsyncClient, headers: dict[str, str]) -> list[JsonObject]:
    resp = await client.get("/api/feeding/plan", headers=headers)
    assert resp.status_code == 200, resp.text
    return json_objects(resp.json()["lines"])


def _by_id(lines: list[JsonObject]) -> dict[str, JsonObject]:
    by_id = {str(line["line_id"]): line for line in lines}
    assert len(by_id) == len(lines), lines
    return by_id


def _only(lines: list[JsonObject], bucket: str, segment: str) -> JsonObject:
    matches = [line for line in lines if line["bucket"] == bucket and line["segment"] == segment]
    assert len(matches) == 1, (bucket, segment, lines)
    return matches[0]


async def _save(
    client: httpx.AsyncClient, headers: dict[str, str], bucket: str, kg: object
) -> httpx.Response:
    return await client.post(
        "/api/feeding/settings", json={"bucket": bucket, "daily_kg_per_head": kg}, headers=headers
    )


async def _reset(client: httpx.AsyncClient, headers: dict[str, str], bucket: str) -> httpx.Response:
    return await client.delete(f"/api/feeding/settings/{bucket}", headers=headers)


async def _user_id(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    me = await client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    return json_int(me.json()["id"])


async def _history(farm_id: int) -> list[tuple[str, str, float | None, float | None, int | None]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(BucketFeedSettingHistory)
                .where(BucketFeedSettingHistory.farm_id == farm_id)
                .order_by(BucketFeedSettingHistory.id)
            )
        ).scalars()
        return [
            (row.bucket, row.reason, row.previous_kg, row.new_kg, row.changed_by_id) for row in rows
        ]


async def _settings(farm_id: int) -> dict[str, tuple[float, int | None]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(select(BucketFeedSetting).where(BucketFeedSetting.farm_id == farm_id))
        ).scalars()
        return {row.bucket: (row.daily_kg_per_head, row.updated_by_id) for row in rows}


async def _archive_legacy(farm_id: int, bucket: str, kg: float) -> None:
    async with get_sessionmaker()() as db:
        db.add(
            BucketFeedSettingHistory(
                farm_id=farm_id, bucket=bucket, previous_kg=kg, new_kg=None, reason="LEGACY_RESET"
            )
        )
        await db.commit()


# ---------------------------------------------------------------------------
# The finding's scenario, end to end through the API
# ---------------------------------------------------------------------------
async def test_finding_scenario_recovery_creep_row_no_longer_drives_the_does(
    client: httpx.AsyncClient,
) -> None:
    """fe-operations-1: RECOVERY has 1 doe and 2 kids aged 20 days. The plan
    showed 'Creep feed (14-30 d) 0.1 [Edit]'; saving it set the does to the
    creep amount. Now the creep line is not editable, the bucket's editable
    line is the doe's, and saving the editable line's own amount (what the
    bucket dialog pre-fills) changes neither the doe nor the kids."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await _add_animals(farm_id, [("DOE", "RECOVERY", "F", 900, None)])
    await _add_kids(farm_id, ids["DOE"], [20, 20])

    before = await _lines(client, owner)
    creep = _only(before, "RECOVERY", "CREEP_BAND")
    doe = _only(before, "RECOVERY", "ALL")
    assert (creep["heads"], creep["kg_per_head"], creep["creep_band"]) == (2, 0.1, "14–30 d")
    assert creep["editable"] is False
    assert doe["editable"] is True
    assert (doe["setting_source"], doe["setting_kg_per_head"]) == ("default", None)
    # Unweighed doe: the seeded (DM-consistent) default, nowhere near creep.
    assert doe["kg_per_head"] == doe["automatic_kg_per_head"]
    assert doe["kg_per_head"] > 1.0

    # The only editable line's own amount is the bucket's ration.
    editable = [line for line in before if line["bucket"] == "RECOVERY" and line["editable"]]
    assert editable == [doe]
    assert (await _save(client, owner, "RECOVERY", doe["kg_per_head"])).status_code == 204
    after = await _lines(client, owner)
    assert _only(after, "RECOVERY", "ALL")["kg_per_head"] == doe["kg_per_head"]
    creep_after = _only(after, "RECOVERY", "CREEP_BAND")
    assert (creep_after["kg_per_head"], creep_after["daily_kg"]) == (0.1, 0.2)
    assert creep_after["setting_source"] == "default"


async def test_a_creep_sized_fixed_amount_is_exposed_so_it_can_be_flagged(
    client: httpx.AsyncClient,
) -> None:
    """If someone does fix Recovery at a creep-sized 0.15 kg on purpose, the
    plan must expose everything the below-need warning needs: the override
    source, the fixed amount, the automatic amount, and (weighed) the dry
    matter need — while the kids stay on their ramp."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await _add_animals(farm_id, [("DOE", "RECOVERY", "F", 900, 32.0)])
    await _add_kids(farm_id, ids["DOE"], [20, 40])
    automatic = _only(await _lines(client, owner), "RECOVERY", "ALL")
    assert automatic["basis"] == "weight"

    assert (await _save(client, owner, "RECOVERY", 0.15)).status_code == 204
    lines = await _lines(client, owner)
    doe = _only(lines, "RECOVERY", "ALL")
    assert doe["kg_per_head"] == pytest.approx(0.15)
    assert (doe["basis"], doe["setting_source"]) == ("flat", "override")
    assert doe["setting_kg_per_head"] == pytest.approx(0.15)
    assert doe["automatic_kg_per_head"] == automatic["kg_per_head"]
    assert doe["mean_weight_kg"] == pytest.approx(32.0)
    assert doe["dmi_target_kg_per_head"] == automatic["dmi_target_kg_per_head"]
    # 0.15 kg as fed supplies well under 85 % of the dry-matter need.
    assert doe["dm_kg_per_head"] < 0.85 * doe["dmi_target_kg_per_head"]
    creep = {
        line["creep_band"]: line["kg_per_head"] for line in lines if line["segment"] == "CREEP_BAND"
    }
    assert creep == {"14–30 d": 0.1, "31–45 d": 0.2}


# ---------------------------------------------------------------------------
# Semantics across every bucket: fixed adult lines, untouched creep, and an
# automatic amount that is exactly the plan without the setting
# ---------------------------------------------------------------------------
_HERD: list[tuple[str, str, str, int | None, float | None]] = [
    ("BR-DOE-1", "BREEDING", "F", 800, 30.0),
    ("BR-DOE-2", "BREEDING", "F", 900, 34.0),
    ("BR-BUCK", "BREEDING", "M", 1000, 40.0),
    ("REC-DOE", "RECOVERY", "F", 900, 32.0),
    ("MK-YOUNG", "MALE_KIDS", "M", 60, None),
    ("MK-OLD", "MALE_KIDS", "M", 150, 18.0),
    ("FK-1", "FEMALE_KIDS", "F", 200, None),
    ("QU-1", "QUARANTINE", "F", 400, 25.0),
    ("RS-1", "RESTING", "F", 900, 35.0),
    ("FD-1", "FOUNDATION", "F", 220, 20.0),
]
_FIXED = {
    "BREEDING": 1.111,
    "RECOVERY": 1.777,
    "MALE_KIDS": 0.888,
    "FEMALE_KIDS": 0.666,
    "QUARANTINE": 0.999,
    "RESTING": 1.234,
    "FOUNDATION": 0.777,
}


async def test_settings_fix_adult_lines_only_and_reset_restores_the_exact_plan(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await _add_animals(farm_id, _HERD)
    await _add_kids(farm_id, ids["REC-DOE"], [20, 40, 55])

    baseline = _by_id(await _lines(client, owner))
    # Both MALE_KIDS recipes, both quarantine-day-0 and BREEDING sexes exist.
    segments = {(line["bucket"], line["segment"]) for line in baseline.values()}
    assert ("BREEDING", "FEMALE") in segments and ("BREEDING", "MALE") in segments
    assert len([line for line in baseline.values() if line["bucket"] == "MALE_KIDS"]) == 2
    for line in baseline.values():
        assert line["setting_source"] == "default"
        assert line["setting_kg_per_head"] is None
        assert line["setting_updated_at"] is None
        assert line["archived_setting_kg_per_head"] is None
        assert line["automatic_kg_per_head"] == line["kg_per_head"]
        assert line["editable"] is (line["segment"] in ("ALL", "FEMALE"))

    for bucket, kg in _FIXED.items():
        assert (await _save(client, owner, bucket, kg)).status_code == 204
    fixed = _by_id(await _lines(client, owner))
    assert fixed.keys() == baseline.keys()
    for line_id, line in fixed.items():
        before = baseline[line_id]
        # The weighed facts and the line's identity never change.
        for key in ("heads", "mean_weight_kg", "dmi_target_kg_per_head", "recipe_dm_pct"):
            assert line[key] == before[key], (line_id, key)
        assert sum(shift["kg"] for shift in line["shifts"]) == pytest.approx(line["daily_kg"])
        if line["segment"] == "CREEP_BAND":
            assert line == before, line_id
            continue
        setting = _FIXED[str(line["bucket"])]
        supplement = SUPPLEMENT_KG if line["segment"] == "MALE" else 0.0
        assert line["kg_per_head"] == pytest.approx(setting + supplement), line_id
        assert line["daily_kg"] == pytest.approx(line["heads"] * (setting + supplement)), line_id
        assert (line["basis"], line["setting_source"]) == ("flat", "override"), line_id
        assert line["setting_kg_per_head"] == pytest.approx(setting), line_id
        assert line["setting_updated_at"] is not None
        # What the plan gives without the setting, supplement included.
        assert line["automatic_kg_per_head"] == pytest.approx(before["kg_per_head"]), line_id
        assert line["supplement_kg"] == (SUPPLEMENT_KG if supplement else None), line_id
        assert line["dm_kg_per_head"] == pytest.approx(
            (setting + supplement) * line["recipe_dm_pct"] / 100, abs=0.0011
        ), line_id

    for bucket in _FIXED:
        assert (await _reset(client, owner, bucket)).status_code == 204, bucket
    # Reset is a true return to automatic: the plan is byte-for-byte the one
    # before any setting (clamp anchored on the seeded default, not on the
    # removed setting).
    assert _by_id(await _lines(client, owner)) == baseline
    history = await _history(farm_id)
    assert [reason for _b, reason, *_rest in history] == ["SET"] * 7 + ["RESET"] * 7


async def test_one_buckets_setting_never_moves_another_bucket(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await _add_animals(farm_id, _HERD)
    await _add_kids(farm_id, ids["REC-DOE"], [20])
    baseline = _by_id(await _lines(client, owner))
    assert (await _save(client, owner, "RECOVERY", 2.2)).status_code == 204
    for line_id, line in _by_id(await _lines(client, owner)).items():
        if line["bucket"] == "RECOVERY" and line["segment"] == "ALL":
            assert line["kg_per_head"] == pytest.approx(2.2)
        else:
            assert line == baseline[line_id], line_id


async def test_buck_only_breeding_bucket_gets_setting_plus_supplement_once(
    client: httpx.AsyncClient,
) -> None:
    """With no does in BREEDING there is no editable line, but an existing
    setting still drives the buck line: setting + 0.5 kg, once."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _add_animals(farm_id, [("BUCK-1", "BREEDING", "M", 1000, 40.0)])
    automatic = _only(await _lines(client, owner), "BREEDING", "MALE")
    assert automatic["editable"] is False
    assert (await _save(client, owner, "BREEDING", 1.2)).status_code == 204
    buck = _only(await _lines(client, owner), "BREEDING", "MALE")
    assert buck["kg_per_head"] == pytest.approx(1.7)
    assert buck["supplement_kg"] == pytest.approx(SUPPLEMENT_KG)
    assert buck["setting_kg_per_head"] == pytest.approx(1.2)
    assert buck["setting_source"] == "override"
    assert buck["editable"] is False
    assert buck["automatic_kg_per_head"] == automatic["kg_per_head"]
    # Re-saving the setting (what a buck-row pre-fill of 1.7 used to do) is
    # no longer possible from a buck line, and the stored base stays 1.2.
    assert (await _settings(farm_id))["BREEDING"][0] == 1.2


# ---------------------------------------------------------------------------
# Attribution and history: one row per REAL change at stored precision
# ---------------------------------------------------------------------------
async def test_history_chain_is_per_real_change_at_gram_precision(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    owner_id = await _user_id(client, owner)
    # ui-bug-03: ration setting needs feeding.rations (the Farm Manager's),
    # no longer the Feeder's feeding.manage.
    manager = await worker_headers(client, owner, "MANAGER", "f02-manager@farm.in")
    manager_id = await _user_id(client, manager)
    await _add_animals(farm_id, [("RS-1", "RESTING", "F", 900, None)])

    assert (await _save(client, owner, "RESTING", 1.6)).status_code == 204
    # 1.6004 rounds to the stored 1.600: not a change, attribution kept.
    assert (await _save(client, manager, "RESTING", 1.6004)).status_code == 204
    assert (await _settings(farm_id))["RESTING"] == (1.6, owner_id)
    # 1.6005 rounds half up to 1.601: a real change, by the manager.
    assert (await _save(client, manager, "RESTING", 1.6005)).status_code == 204
    assert (await _settings(farm_id))["RESTING"] == (1.601, manager_id)
    # The manager (feeding.rations) can reset, attributed.
    assert (await _reset(client, manager, "RESTING")).status_code == 204
    # Re-fixing the same amount after a reset IS a change (from automatic).
    assert (await _save(client, owner, "RESTING", 1.601)).status_code == 204
    # ... and repeating it is not.
    assert (await _save(client, owner, "RESTING", 1.601)).status_code == 204
    assert await _history(farm_id) == [
        ("RESTING", "SET", None, 1.6, owner_id),
        ("RESTING", "SET", 1.6, 1.601, manager_id),
        ("RESTING", "RESET", 1.601, None, manager_id),
        ("RESTING", "SET", None, 1.601, owner_id),
    ]
    line = (await _lines(client, owner))[0]
    assert line["kg_per_head"] == pytest.approx(1.601)


async def test_same_value_repost_keeps_the_attributed_timestamp(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _add_animals(farm_id, [("RS-1", "RESTING", "F", 900, None)])
    assert (await _save(client, owner, "RESTING", 1.4)).status_code == 204
    first = (await _lines(client, owner))[0]["setting_updated_at"]
    assert isinstance(first, str)
    for _ in range(3):
        assert (await _save(client, owner, "RESTING", 1.4)).status_code == 204
    assert (await _lines(client, owner))[0]["setting_updated_at"] == first
    assert len(await _history(farm_id)) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"bucket": "RESTING", "daily_kg_per_head": 0},
        {"bucket": "RESTING", "daily_kg_per_head": -1.2},
        {"bucket": "RESTING", "daily_kg_per_head": 50.001},
        {"bucket": "RESTING", "daily_kg_per_head": 0.0004},
        {"bucket": "RESTING", "daily_kg_per_head": "NaN"},
        {"bucket": "MOON", "daily_kg_per_head": 1.2},
        {"bucket": "resting", "daily_kg_per_head": 1.2},
        {"bucket": "RESTING"},
    ],
)
async def test_rejected_saves_write_neither_a_setting_nor_history(
    client: httpx.AsyncClient, payload: dict[str, Any]
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    resp = await client.post("/api/feeding/settings", json=payload, headers=owner)
    assert resp.status_code == 422, resp.text
    assert await _settings(farm_id) == {}
    assert await _history(farm_id) == []


async def test_boundary_amounts_are_accepted_and_recorded(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    assert (await _save(client, owner, "RESTING", 0.001)).status_code == 204
    assert (await _save(client, owner, "RESTING", 50)).status_code == 204
    assert await _history(farm_id) == [
        ("RESTING", "SET", None, 0.001, await _user_id(client, owner)),
        ("RESTING", "SET", 0.001, 50.0, await _user_id(client, owner)),
    ]


# ---------------------------------------------------------------------------
# DELETE /api/feeding/settings/{bucket}: permissions, tenancy, no-ops
# ---------------------------------------------------------------------------
async def test_reset_without_a_setting_keeps_the_archive_offer_and_writes_nothing(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _add_animals(farm_id, [("RS-1", "RESTING", "F", 900, None)])
    await _archive_legacy(farm_id, "RESTING", 0.3)
    resp = await _reset(client, owner, "RESTING")
    assert resp.status_code == 404, resp.text
    assert await _history(farm_id) == [("RESTING", "LEGACY_RESET", 0.3, None, None)]
    line = (await _lines(client, owner))[0]
    assert line["archived_setting_kg_per_head"] == pytest.approx(0.3)
    assert line["setting_source"] == "default"


async def test_reset_rejects_bucket_spellings_outside_the_vocabulary(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    assert (await _save(client, owner, "RESTING", 1.4)).status_code == 204
    for bucket in ("resting", "RESTING%20", "CREEP", "ALL"):
        resp = await _reset(client, owner, bucket)
        assert resp.status_code == 422, (bucket, resp.text)
    assert (await _settings(farm_id)).keys() == {"RESTING"}


async def test_roles_without_feeding_manage_can_neither_fix_nor_reset(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    assert (await _save(client, owner, "RESTING", 1.4)).status_code == 204
    for code, email in (("CLEANER", "f02-cleaner@farm.in"), ("BUYER", "f02-buyer@farm.in")):
        worker = await worker_headers(client, owner, code, email)
        assert (await _save(client, worker, "RESTING", 0.2)).status_code == 403, code
        assert (await _reset(client, worker, "RESTING")).status_code == 403, code
    assert await _settings(farm_id) == {"RESTING": (1.4, await _user_id(client, owner))}
    assert len(await _history(farm_id)) == 1


async def test_reset_cannot_reach_another_farm(client: httpx.AsyncClient) -> None:
    owner_a = await owner_with_farm(client, email="f02-a@farm.in", farm_name="A")
    owner_b = await owner_with_farm(client, email="f02-b@farm.in", farm_name="B")
    farm_b = int(owner_b["X-Farm-Id"])
    assert (await _save(client, owner_b, "RESTING", 1.9)).status_code == 204
    # A's own farm has nothing to reset; B's row is not reachable from A.
    assert (await _reset(client, owner_a, "RESTING")).status_code == 404
    # Spoofing B's farm header with A's credentials is refused outright.
    spoofed = owner_a | {"X-Farm-Id": str(farm_b)}
    assert (await _reset(client, spoofed, "RESTING")).status_code in (403, 404)
    assert (await _save(client, spoofed, "RESTING", 0.2)).status_code in (403, 404)
    assert (await _settings(farm_b))["RESTING"][0] == 1.9
    assert [reason for _b, reason, *_r in await _history(farm_b)] == ["SET"]
    assert await _history(int(owner_a["X-Farm-Id"])) == []


async def test_board_flag_follows_set_and_reset(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)

    async def board() -> dict[str, JsonObject]:
        resp = await client.get("/api/buckets", headers=owner)
        assert resp.status_code == 200, resp.text
        return {str(row["bucket"]): row for row in json_objects(resp.json())}

    seeded = await board()
    assert all(row["ration_fixed"] is False for row in seeded.values())
    assert (await _save(client, owner, "RECOVERY", 2.1)).status_code == 204
    fixed = await board()
    assert (fixed["RECOVERY"]["daily_kg_per_head"], fixed["RECOVERY"]["ration_fixed"]) == (
        2.1,
        True,
    )
    assert all(row["ration_fixed"] is False for code, row in fixed.items() if code != "RECOVERY")
    assert (await _reset(client, owner, "RECOVERY")).status_code == 204
    assert await board() == seeded


# ---------------------------------------------------------------------------
# The archived legacy value is offered per bucket, on adult lines only
# ---------------------------------------------------------------------------
async def test_archive_offer_is_per_bucket_and_never_on_creep_lines(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ids = await _add_animals(
        farm_id,
        [("REC-DOE", "RECOVERY", "F", 900, 32.0), ("BR-DOE", "BREEDING", "F", 800, 30.0)],
    )
    await _add_kids(farm_id, ids["REC-DOE"], [40])
    await _archive_legacy(farm_id, "RECOVERY", 0.2)
    await _archive_legacy(farm_id, "BREEDING", 2.0)

    lines = await _lines(client, owner)
    assert _only(lines, "RECOVERY", "ALL")["archived_setting_kg_per_head"] == pytest.approx(0.2)
    assert _only(lines, "RECOVERY", "CREEP_BAND")["archived_setting_kg_per_head"] is None
    assert _only(lines, "BREEDING", "FEMALE")["archived_setting_kg_per_head"] == pytest.approx(2.0)
    # Archived means NOT applied.
    assert _only(lines, "RECOVERY", "ALL")["setting_source"] == "default"

    # Acting on BREEDING clears only BREEDING's offer.
    assert (await _save(client, owner, "BREEDING", 1.5)).status_code == 204
    assert (await _reset(client, owner, "BREEDING")).status_code == 204
    lines = await _lines(client, owner)
    assert _only(lines, "BREEDING", "FEMALE")["archived_setting_kg_per_head"] is None
    assert _only(lines, "RECOVERY", "ALL")["archived_setting_kg_per_head"] == pytest.approx(0.2)
    assert _only(lines, "RECOVERY", "ALL")["archived_setting_at"] is not None


# ---------------------------------------------------------------------------
# Concurrent writers (two sessions, the second provably blocked on the first)
# ---------------------------------------------------------------------------
async def _wait_until_a_backend_waits_on_a_lock(timeout_s: float = 15.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    async with get_engine().connect() as probe:
        while True:
            waiting = (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one()
            # pg_stat_activity is snapshotted per transaction: end it.
            await probe.rollback()
            if waiting >= 1:
                return
            assert loop.time() < deadline, "the second writer never blocked"
            await asyncio.sleep(0.02)


async def _race(
    farm_id: int,
    first: Callable[[AsyncSession], Awaitable[bool]],
    second: Callable[[AsyncSession], Awaitable[bool]],
) -> tuple[bool, bool]:
    """Run ``first`` uncommitted, start ``second`` until it blocks on the
    first's lock, then commit the first and let the second finish."""

    async def run_second() -> bool:
        async with get_sessionmaker()() as db:
            changed = await second(db)
            await db.commit()
            return changed

    async with get_sessionmaker()() as db:
        first_changed = await first(db)
        task = asyncio.create_task(run_second())
        try:
            await _wait_until_a_backend_waits_on_a_lock()
        finally:
            await db.commit()
    return first_changed, await asyncio.wait_for(task, timeout=15)


async def _owner_farm(client: httpx.AsyncClient) -> tuple[int, int]:
    owner = await owner_with_farm(client)
    return int(owner["X-Farm-Id"]), await _user_id(client, owner)


async def _seed_setting(farm_id: int, actor: int, kg: float) -> None:
    async with get_sessionmaker()() as db:
        assert await set_daily_kg_per_head(db, farm_id, "RESTING", kg, actor_id=actor)
        await db.commit()


async def test_concurrent_first_saves_chain_into_one_row(client: httpx.AsyncClient) -> None:
    farm_id, actor = await _owner_farm(client)
    changed = await _race(
        farm_id,
        lambda db: set_daily_kg_per_head(db, farm_id, "RESTING", 1.6, actor_id=actor),
        lambda db: set_daily_kg_per_head(db, farm_id, "RESTING", 1.8, actor_id=actor),
    )
    assert changed == (True, True)
    assert await _settings(farm_id) == {"RESTING": (1.8, actor)}
    assert await _history(farm_id) == [
        ("RESTING", "SET", None, 1.6, actor),
        ("RESTING", "SET", 1.6, 1.8, actor),
    ]


async def test_concurrent_identical_first_saves_record_one_change(
    client: httpx.AsyncClient,
) -> None:
    farm_id, actor = await _owner_farm(client)
    changed = await _race(
        farm_id,
        lambda db: set_daily_kg_per_head(db, farm_id, "RESTING", 1.6, actor_id=actor),
        lambda db: set_daily_kg_per_head(db, farm_id, "RESTING", 1.6, actor_id=actor),
    )
    assert changed == (True, False)
    assert await _history(farm_id) == [("RESTING", "SET", None, 1.6, actor)]


async def test_concurrent_resets_record_one_reset(client: httpx.AsyncClient) -> None:
    farm_id, actor = await _owner_farm(client)
    await _seed_setting(farm_id, actor, 1.6)
    changed = await _race(
        farm_id,
        lambda db: clear_daily_kg_per_head(db, farm_id, "RESTING", actor_id=actor),
        lambda db: clear_daily_kg_per_head(db, farm_id, "RESTING", actor_id=actor),
    )
    assert changed == (True, False)
    assert await _settings(farm_id) == {}
    assert await _history(farm_id) == [
        ("RESTING", "SET", None, 1.6, actor),
        ("RESTING", "RESET", 1.6, None, actor),
    ]


async def test_reset_racing_a_change_records_the_value_it_cleared(
    client: httpx.AsyncClient,
) -> None:
    farm_id, actor = await _owner_farm(client)
    await _seed_setting(farm_id, actor, 1.6)
    changed = await _race(
        farm_id,
        lambda db: set_daily_kg_per_head(db, farm_id, "RESTING", 1.8, actor_id=actor),
        lambda db: clear_daily_kg_per_head(db, farm_id, "RESTING", actor_id=actor),
    )
    assert changed == (True, True)
    assert await _settings(farm_id) == {}
    assert await _history(farm_id) == [
        ("RESTING", "SET", None, 1.6, actor),
        ("RESTING", "SET", 1.6, 1.8, actor),
        ("RESTING", "RESET", 1.8, None, actor),
    ]


async def test_change_racing_a_reset_starts_again_from_automatic(
    client: httpx.AsyncClient,
) -> None:
    farm_id, actor = await _owner_farm(client)
    await _seed_setting(farm_id, actor, 1.6)
    changed = await _race(
        farm_id,
        lambda db: clear_daily_kg_per_head(db, farm_id, "RESTING", actor_id=actor),
        lambda db: set_daily_kg_per_head(db, farm_id, "RESTING", 2.0, actor_id=actor),
    )
    assert changed == (True, True)
    assert await _settings(farm_id) == {"RESTING": (2.0, actor)}
    assert await _history(farm_id) == [
        ("RESTING", "SET", None, 1.6, actor),
        ("RESTING", "RESET", 1.6, None, actor),
        ("RESTING", "SET", None, 2.0, actor),
    ]


# ---------------------------------------------------------------------------
# Migration c5e7a9b1d3f4 over realistic pre-existing rows
# ---------------------------------------------------------------------------
def _migration(connection: Connection, direction: str) -> None:
    path = Path(__file__).parents[1] / "alembic" / "versions" / MIGRATION
    spec = spec_from_file_location("f02_independent_bucket_ration_attribution", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


def _raw_settings(connection: Connection) -> dict[tuple[int, str], str]:
    rows = connection.execute(
        text("SELECT farm_id, bucket, daily_kg_per_head::text FROM bucket_feed_settings")
    )
    return {(farm_id, bucket): kg for farm_id, bucket, kg in rows}


def _raw_history(connection: Connection) -> list[tuple[Any, ...]]:
    rows = connection.execute(
        text(
            "SELECT farm_id, bucket, previous_kg::text, new_kg::text, reason, changed_by_id, "
            "changed_at IS NOT NULL FROM bucket_feed_setting_history ORDER BY id"
        )
    )
    return [tuple(row) for row in rows]


def _untouched_state(connection: Connection) -> tuple[Any, ...]:
    """Everything the migration must leave alone."""
    definitions = connection.execute(
        text(
            "SELECT code, daily_kg_per_head::text, sort_order FROM bucket_definitions ORDER BY code"
        )
    ).all()
    animals = connection.execute(
        text("SELECT id, farm_id, current_bucket FROM animals ORDER BY id")
    ).all()
    farms = connection.execute(text("SELECT id, name FROM farms ORDER BY id")).all()
    return (tuple(definitions), tuple(animals), tuple(farms))


def _columns(connection: Connection) -> set[str]:
    return {
        row[0]
        for row in connection.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'bucket_feed_settings'"
            )
        )
    }


def _has_history_table(connection: Connection) -> bool:
    return bool(
        connection.execute(
            text("SELECT to_regclass('bucket_feed_setting_history') IS NOT NULL")
        ).scalar_one()
    )


async def _insert_legacy(connection: Any, rows: dict[tuple[int, str], str]) -> None:
    for (farm_id, bucket), kg in rows.items():
        await connection.execute(
            text(
                "INSERT INTO bucket_feed_settings (farm_id, bucket, daily_kg_per_head) "
                "VALUES (:farm_id, :bucket, CAST(:kg AS NUMERIC))"
            ),
            {"farm_id": farm_id, "bucket": bucket, "kg": kg},
        )


async def test_migration_archives_every_override_offers_it_back_and_touches_nothing_else(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client, email="mig-ia@farm.in", farm_name="A")
    owner_b = await owner_with_farm(client, email="mig-ib@farm.in", farm_name="B")
    owner_c = await owner_with_farm(client, email="mig-ic@farm.in", farm_name="C")
    farm_a, farm_b, farm_c = (int(h["X-Farm-Id"]) for h in (owner_a, owner_b, owner_c))
    ids = await _add_animals(
        farm_a,
        [("A-REC", "RECOVERY", "F", 900, 32.0), ("A-BR", "BREEDING", "F", 800, 30.0)],
    )
    await _add_kids(farm_a, ids["A-REC"], [40])
    await _add_animals(farm_b, [("B-RS", "RESTING", "F", 900, None)])
    # Realistic legacy values: a creep-derived Recovery value, the buck
    # line's supplemented amount, a weighed pre-fill; the extreme stored
    # bounds on another farm; farm B never saved anything.
    legacy = {
        (farm_a, "RECOVERY"): "0.200",
        (farm_a, "BREEDING"): "2.000",
        (farm_a, "FOUNDATION"): "1.333",
        (farm_c, "QUARANTINE"): "0.001",
        (farm_c, "MALE_KIDS"): "50.000",
    }
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(_migration, "downgrade")
            await _insert_legacy(connection, legacy)
            untouched = await connection.run_sync(_untouched_state)

            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_raw_settings) == {}
            assert await connection.run_sync(_raw_history) == [
                (farm, bucket, kg, None, "LEGACY_RESET", None, True)
                for (farm, bucket), kg in sorted(legacy.items())
            ]
            assert await connection.run_sync(_untouched_state) == untouched
            assert {"updated_by_id", "updated_at"} <= await connection.run_sync(_columns)

            # The plan on the migrated data: automatic, with the archived
            # value offered on the adult lines only, and nothing for farm B.
            session = AsyncSession(bind=connection, expire_on_commit=False)
            try:
                farm_a_row = await session.get(Farm, farm_a)
                farm_b_row = await session.get(Farm, farm_b)
                assert farm_a_row is not None and farm_b_row is not None
                plan_a = await feeding_plan(session, farm_a_row)
                plan_b = await feeding_plan(session, farm_b_row)
            finally:
                await session.close()
            by_key = {(line["bucket"], line["segment"]): line for line in plan_a}
            recovery = by_key[("RECOVERY", "ALL")]
            assert recovery["setting_source"] == "default"
            assert recovery["basis"] == "weight"
            assert recovery["archived_setting_kg_per_head"] == pytest.approx(0.2)
            assert recovery["archived_setting_at"] is not None
            assert by_key[("RECOVERY", "CREEP_BAND")]["archived_setting_kg_per_head"] is None
            assert by_key[("BREEDING", "FEMALE")]["archived_setting_kg_per_head"] == pytest.approx(
                2.0
            )
            assert all(line["archived_setting_kg_per_head"] is None for line in plan_b)
            assert all(line["setting_source"] == "default" for line in plan_a + plan_b)
        finally:
            await transaction.rollback()


async def test_migration_downgrade_honours_every_post_release_action(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client, email="mig-da@farm.in", farm_name="A")
    owner_b = await owner_with_farm(client, email="mig-db@farm.in", farm_name="B")
    farm_a, farm_b = int(owner_a["X-Farm-Id"]), int(owner_b["X-Farm-Id"])
    actor_a = await _user_id(client, owner_a)
    actor_b = await _user_id(client, owner_b)
    legacy = {
        (farm_a, "RECOVERY"): "0.250",  # untouched after release -> restored
        (farm_a, "BREEDING"): "2.000",  # re-fixed at 1.6 -> 1.6 kept
        (farm_a, "FOUNDATION"): "1.200",  # restored as-is, then reset -> automatic
        (farm_a, "RESTING"): "1.500",  # re-fixed at the SAME value -> 1.5 kept
        (farm_b, "QUARANTINE"): "0.300",  # untouched -> restored
    }
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(_migration, "downgrade")
            await _insert_legacy(connection, legacy)
            await connection.run_sync(_migration, "upgrade")

            # The farms act after the release, through the real service.
            session = AsyncSession(bind=connection, expire_on_commit=False)
            try:
                assert await set_daily_kg_per_head(
                    session, farm_a, "BREEDING", 1.6, actor_id=actor_a
                )
                assert await set_daily_kg_per_head(
                    session, farm_a, "FOUNDATION", 1.2, actor_id=actor_a
                )
                assert await clear_daily_kg_per_head(
                    session, farm_a, "FOUNDATION", actor_id=actor_a
                )
                assert await set_daily_kg_per_head(
                    session, farm_a, "RESTING", 1.5, actor_id=actor_a
                )
                # New choices on buckets that had no legacy row.
                assert await set_daily_kg_per_head(
                    session, farm_b, "RESTING", 1.7, actor_id=actor_b
                )
                assert await set_daily_kg_per_head(
                    session, farm_b, "DELIVERY", 2.0, actor_id=actor_b
                )
                assert await clear_daily_kg_per_head(session, farm_b, "DELIVERY", actor_id=actor_b)
                # A reset where nothing is fixed is a no-op (no history row).
                assert not await clear_daily_kg_per_head(
                    session, farm_b, "QUARANTINE", actor_id=actor_b
                )
                await session.flush()
            finally:
                await session.close()

            await connection.run_sync(_migration, "downgrade")
            expected = {
                (farm_a, "RECOVERY"): "0.250",
                (farm_a, "BREEDING"): "1.600",
                (farm_a, "RESTING"): "1.500",
                (farm_b, "QUARANTINE"): "0.300",
                (farm_b, "RESTING"): "1.700",
            }
            assert await connection.run_sync(_raw_settings) == expected
            assert not await connection.run_sync(_has_history_table)
            assert {"updated_by_id", "updated_at"}.isdisjoint(await connection.run_sync(_columns))

            # Repeat runs: up/down again is exact and idempotent.
            for _ in range(2):
                await connection.run_sync(_migration, "upgrade")
                assert await connection.run_sync(_raw_settings) == {}
                assert len(await connection.run_sync(_raw_history)) == len(expected)
                await connection.run_sync(_migration, "downgrade")
                assert await connection.run_sync(_raw_settings) == expected
        finally:
            await transaction.rollback()
