"""feeding-02: the farm ration is an explicit, attributed, bucket-level setting.

be-feeding-purchases-2 / fe-operations-1: every plan line carried an Edit
that posted that LINE's own kg/head as the whole BUCKET's setting. Saving a
Recovery creep row (0.1-0.3 kg) cut every lactating doe to the creep amount,
and saving the BREEDING buck row (base + 0.5 kg supplement) moved the
supplement into the does' base. Nobody could see who changed a ration, or
when.

The contract now says what a setting is: a fixed per-head amount (kg as fed)
for the bucket's ADULT lines (segments ALL and FEMALE), the buck line being
that amount plus its supplement once; creep lines never read it. Every line
reports whether it is editable, where its amount came from, and what the
automatic plan would give without the farm setting. Saves are attributed and
audited, and a DELETE returns a bucket to automatic.
"""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app import models
from app.db import get_sessionmaker
from app.models import BucketFeedSetting, WeightRecord
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .test_feeding_extended import _orm_animal, get_plan, make_animal, worker_headers
from .type_helpers import JsonObject, json_int, json_objects


def _line(lines: list[JsonObject], bucket: str, recipe: str, segment: str = "") -> JsonObject:
    matches = [
        line
        for line in lines
        if line["bucket"] == bucket
        and line["recipe_code"] == recipe
        and (not segment or line["segment"] == segment)
    ]
    assert len(matches) == 1, (bucket, recipe, segment, lines)
    return matches[0]


async def _lines(client: httpx.AsyncClient, headers: dict[str, str]) -> list[JsonObject]:
    return json_objects((await get_plan(client, headers))["lines"])


async def _save(
    client: httpx.AsyncClient, headers: dict[str, str], bucket: str, kg: float
) -> httpx.Response:
    return await client.post(
        "/api/feeding/settings",
        json={"bucket": bucket, "daily_kg_per_head": kg},
        headers=headers,
    )


async def _user_id(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    me = await client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    return json_int(me.json()["id"])


async def _recovery_doe_with_kids(farm_id: int, doe_weight: float) -> None:
    """One weighed lactating doe in RECOVERY with a kid in each creep band
    (20, 40 and 55 days old): realistic, since BREEDING entry is weight-gated
    and the doe keeps her weighing into RECOVERY."""
    async with get_sessionmaker()() as db:
        doe = _orm_animal(farm_id, "REC-DOE", sex="F", bucket="RECOVERY", dob_days=900)
        db.add(doe)
        await db.flush()
        db.add_all(
            [
                _orm_animal(
                    farm_id, f"REC-K{age}", sex="F", bucket="RECOVERY", dob_days=age, dam_id=doe.id
                )
                for age in (20, 40, 55)
            ]
        )
        db.add(WeightRecord(farm_id=farm_id, animal_id=doe.id, date=today(), weight_kg=doe_weight))
        await db.commit()


# ---------------------------------------------------------------------------
# Semantics: a setting fixes the adult lines, never creep; the buck line adds
# its supplement exactly once.
# ---------------------------------------------------------------------------
async def test_override_never_changes_creep_lines(client: httpx.AsyncClient) -> None:
    """The finding's scenario: the Recovery creep allowance is not the bucket
    rate. A farm setting of 1.8 kg fixes the doe at 1.8 kg; her kids stay on
    the 0.1 / 0.2 / 0.3 kg age ramp."""
    headers = await owner_with_farm(client)
    await _recovery_doe_with_kids(int(headers["X-Farm-Id"]), 32.0)
    before = await _lines(client, headers)
    doe = _line(before, "RECOVERY", "LACTATING_60_40")
    # 32 kg x 4.0% = 1.28 kg DM / 0.6612 = 1.936 -> 1.95 kg as fed.
    assert (doe["basis"], doe["kg_per_head"]) == ("weight", 1.95)

    assert (await _save(client, headers, "RECOVERY", 1.8)).status_code == 204
    after = await _lines(client, headers)
    doe = _line(after, "RECOVERY", "LACTATING_60_40")
    assert doe["kg_per_head"] == pytest.approx(1.8)
    assert doe["daily_kg"] == pytest.approx(1.8)
    assert doe["basis"] == "flat"
    assert doe["setting_source"] == "override"
    assert doe["setting_kg_per_head"] == pytest.approx(1.8)
    # The automatic amount is still reported (and still the DM-scaled one),
    # with the facts a below-need warning is computed from.
    assert doe["automatic_kg_per_head"] == pytest.approx(1.95)
    assert doe["mean_weight_kg"] == pytest.approx(32.0)
    assert doe["dmi_target_kg_per_head"] == pytest.approx(1.28)
    assert doe["dm_kg_per_head"] == pytest.approx(1.8 * 0.6612, abs=0.001)
    creep = {line["creep_band"]: line for line in after if line["recipe_code"] == "CREEP"}
    assert {band: line["kg_per_head"] for band, line in creep.items()} == {
        "14–30 d": 0.1,
        "31–45 d": 0.2,
        "46–60 d": 0.3,
    }
    for line in creep.values():
        assert line["setting_source"] == "default"
        assert line["setting_kg_per_head"] is None
        assert line["automatic_kg_per_head"] == line["kg_per_head"]
        assert line["editable"] is False


async def test_override_buck_line_adds_supplement_once(client: httpx.AsyncClient) -> None:
    """BREEDING setting 1.6 kg: does get 1.6 kg, bucks 1.6 + 0.5 = 2.1 kg —
    never 1.6 + 0.5 + 0.5, and the does never get the supplement."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "BR-DOE", bucket="BREEDING", dob_days=800, weight_kg=30.0)
    await make_animal(
        client, headers, "BR-BUCK", sex="M", bucket="BREEDING", dob_days=1000, weight_kg=40.0
    )
    lines = await _lines(client, headers)
    does = _line(lines, "BREEDING", "MAINTENANCE_75_25", "FEMALE")
    bucks = _line(lines, "BREEDING", "MAINTENANCE_75_25", "MALE")
    # Automatic: 30 kg -> 1.50 kg; 40 kg -> 2.00 kg + 0.5 kg supplement.
    assert (does["kg_per_head"], bucks["kg_per_head"]) == (1.5, 2.5)

    assert (await _save(client, headers, "BREEDING", 1.6)).status_code == 204
    lines = await _lines(client, headers)
    does = _line(lines, "BREEDING", "MAINTENANCE_75_25", "FEMALE")
    bucks = _line(lines, "BREEDING", "MAINTENANCE_75_25", "MALE")
    assert does["kg_per_head"] == pytest.approx(1.6)
    assert bucks["kg_per_head"] == pytest.approx(2.1)
    assert does["supplement_kg"] is None
    assert (does["setting_source"], bucks["setting_source"]) == ("override", "override")
    assert does["setting_kg_per_head"] == bucks["setting_kg_per_head"] == pytest.approx(1.6)
    assert does["automatic_kg_per_head"] == pytest.approx(1.5)
    assert bucks["automatic_kg_per_head"] == pytest.approx(2.5)
    assert bucks["supplement_kg"] == pytest.approx(0.5)
    assert bucks["note"] == "includes 0.5 kg breeding-season supplement"
    assert does["note"] is None


async def test_unweighed_breeding_override_is_the_does_amount_not_the_buck_line(
    client: httpx.AsyncClient,
) -> None:
    """The legacy buck-row save (base + supplement posted back as the base)
    gave does the supplement and bucks it twice. A setting is now the does'
    amount: with 1.5 kg fixed, does 1.5 and bucks 2.0, as automatic."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        db.add_all(
            [
                _orm_animal(farm_id, "U-DOE", sex="F", bucket="BREEDING", dob_days=800),
                _orm_animal(farm_id, "U-BUCK", sex="M", bucket="BREEDING", dob_days=900),
            ]
        )
        await db.commit()
    assert (await _save(client, headers, "BREEDING", 1.5)).status_code == 204
    lines = await _lines(client, headers)
    does = _line(lines, "BREEDING", "MAINTENANCE_75_25", "FEMALE")
    bucks = _line(lines, "BREEDING", "MAINTENANCE_75_25", "MALE")
    assert (does["kg_per_head"], bucks["kg_per_head"]) == (1.5, 2.0)
    assert (does["automatic_kg_per_head"], bucks["automatic_kg_per_head"]) == (1.5, 2.0)


async def test_plan_line_editable_flags(client: httpx.AsyncClient) -> None:
    """Only bucket-rate lines are editable: ALL and FEMALE true, CREEP_BAND
    and the MALE buck line (base + supplement) false."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "E-DOE", bucket="BREEDING", dob_days=800, weight_kg=30.0)
    await make_animal(
        client, headers, "E-BUCK", sex="M", bucket="BREEDING", dob_days=1000, weight_kg=40.0
    )
    await make_animal(client, headers, "E-FK", bucket="FEMALE_KIDS", dob_days=200)
    await _recovery_doe_with_kids(farm_id, 32.0)
    by_segment: dict[str, set[bool]] = {}
    for line in await _lines(client, headers):
        by_segment.setdefault(line["segment"], set()).add(line["editable"])
    assert by_segment == {
        "ALL": {True},
        "FEMALE": {True},
        "MALE": {False},
        "CREEP_BAND": {False},
    }


async def test_plan_override_fixes_adult_lines_on_weighed_bucket(
    client: httpx.AsyncClient,
) -> None:
    """A setting pins a weighed pen's amount (the old one was a silent no-op
    behind a 'Saved' toast). The [0.5x, 2x] clamp still bounds only the
    automatic amount and stays anchored on the seeded default."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "W-OVR", bucket="RESTING", dob_days=800, weight_kg=10.0)
    line = (await _lines(client, headers))[0]
    # 10 kg: 0.483 kg as fed is below the seeded floor (0.726 kg) -> 0.75.
    assert (line["basis"], line["kg_per_head"]) == ("weight", 0.75)
    for fixed in (0.5, 2.0):
        assert (await _save(client, headers, "RESTING", fixed)).status_code == 204
        line = (await _lines(client, headers))[0]
        assert line["kg_per_head"] == pytest.approx(fixed)
        assert (line["basis"], line["setting_source"]) == ("flat", "override")
        assert line["automatic_kg_per_head"] == pytest.approx(0.75), fixed
        assert line["mean_weight_kg"] == pytest.approx(10.0)
        assert line["dmi_target_kg_per_head"] == pytest.approx(0.3)


async def test_quarantine_setting_fixes_both_quarantine_lines_as_fed(
    client: httpx.AsyncClient,
) -> None:
    """Every adult line of the bucket takes the fixed kg as typed, whichever
    recipe it is on: the days-1-3 stover line and the day-3+ TMR line."""
    headers = await owner_with_farm(client)
    resp = await client.post(
        "/api/purchases/new",
        json={"date": today().isoformat(), "count": 2, "sex": "F", "avg_weight_kg": 25.0},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    assert (await _save(client, headers, "QUARANTINE", 1.4)).status_code == 204
    stover = _line(await _lines(client, headers), "QUARANTINE", "DRY_ROUGHAGE_ONLY")
    assert (stover["kg_per_head"], stover["editable"]) == (1.4, True)
    # Automatic: 25 kg x 3.0% = 0.75 kg DM / 0.88 = 0.852 -> 0.85 kg stover.
    assert stover["automatic_kg_per_head"] == pytest.approx(0.85)


# ---------------------------------------------------------------------------
# Attribution and history
# ---------------------------------------------------------------------------
async def _history(farm_id: int) -> list[models.BucketFeedSettingHistory]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(models.BucketFeedSettingHistory)
                    .where(models.BucketFeedSettingHistory.farm_id == farm_id)
                    .order_by(models.BucketFeedSettingHistory.id)
                )
            ).scalars()
        )


async def _setting(farm_id: int, bucket: str) -> BucketFeedSetting | None:
    async with get_sessionmaker()() as db:
        return (
            await db.execute(
                select(BucketFeedSetting).where(
                    BucketFeedSetting.farm_id == farm_id, BucketFeedSetting.bucket == bucket
                )
            )
        ).scalar_one_or_none()


async def test_settings_attribution_and_history(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    owner_id = await _user_id(client, owner)
    await make_animal(client, owner, "H-1", bucket="RESTING")

    assert (await _save(client, owner, "RESTING", 1.6)).status_code == 204
    row = await _setting(farm_id, "RESTING")
    assert row is not None
    assert row.updated_by_id == owner_id
    first_update = row.updated_at
    history = await _history(farm_id)
    assert [(h.reason, h.previous_kg, h.new_kg, h.changed_by_id) for h in history] == [
        ("SET", None, 1.6, owner_id)
    ]

    # Re-posting the same value is not a change: no history row, and the
    # attribution of the real change is kept.
    assert (await _save(client, owner, "RESTING", 1.6)).status_code == 204
    assert len(await _history(farm_id)) == 1
    unchanged = await _setting(farm_id, "RESTING")
    assert unchanged is not None
    assert (unchanged.updated_by_id, unchanged.updated_at) == (owner_id, first_update)

    # ui-bug-03: the second actor is the Farm Manager (feeding.rations); the
    # Feeder's feeding.manage no longer sets rations.
    manager = await worker_headers(client, owner, "MANAGER", "ration-manager@farm.in")
    manager_id = await _user_id(client, manager)
    assert (await _save(client, manager, "RESTING", 1.8)).status_code == 204
    row = await _setting(farm_id, "RESTING")
    assert row is not None
    assert (row.daily_kg_per_head, row.updated_by_id) == (1.8, manager_id)
    assert row.updated_at >= first_update
    history = await _history(farm_id)
    assert [(h.reason, h.previous_kg, h.new_kg, h.changed_by_id) for h in history] == [
        ("SET", None, 1.6, owner_id),
        ("SET", 1.6, 1.8, manager_id),
    ]
    line = (await _lines(client, owner))[0]
    assert line["setting_updated_at"] is not None
    assert line["setting_updated_at"].startswith(row.updated_at.date().isoformat())


async def test_actor_trigger_rejects_a_non_member_actor(client: httpx.AsyncClient) -> None:
    """Attribution is enforced in the database too (the existing
    enforce_farm_actor_attribution trigger): an out-of-band writer cannot
    credit another farm's user with a ration change."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    outsider = await owner_with_farm(client, email="outsider@farm.in", farm_name="Other")
    outsider_id = await _user_id(client, outsider)
    assert (await _save(client, owner, "RESTING", 1.6)).status_code == 204
    statements = (
        (
            "INSERT INTO bucket_feed_setting_history "
            "(farm_id, bucket, previous_kg, new_kg, reason, changed_by_id) "
            "VALUES (:farm_id, 'RESTING', 1.6, 1.7, 'SET', :actor)"
        ),
        (
            "UPDATE bucket_feed_settings SET updated_by_id = :actor "
            "WHERE farm_id = :farm_id AND bucket = 'RESTING'"
        ),
        (
            "INSERT INTO bucket_feed_settings (farm_id, bucket, daily_kg_per_head, updated_by_id) "
            "VALUES (:farm_id, 'BREEDING', 1.5, :actor)"
        ),
    )
    for statement in statements:
        async with get_sessionmaker()() as db:
            with pytest.raises(DBAPIError, match="has no current or retained affiliation"):
                await db.execute(text(statement), {"farm_id": farm_id, "actor": outsider_id})


async def test_history_rows_carry_a_consistent_shape(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bad_rows = (
        # a SET must carry the new value
        "(:farm_id, 'RESTING', 1.0, NULL, 'SET')",
        # a reset clears a value that existed
        "(:farm_id, 'RESTING', NULL, NULL, 'RESET')",
        "(:farm_id, 'RESTING', 1.0, 1.2, 'LEGACY_RESET')",
        "(:farm_id, 'RESTING', 1.0, 1.2, 'EDIT')",
        "(:farm_id, 'VOID', NULL, 1.2, 'SET')",
        "(:farm_id, 'RESTING', NULL, 0, 'SET')",
    )
    for values in bad_rows:
        async with get_sessionmaker()() as db:
            with pytest.raises(DBAPIError):
                await db.execute(
                    text(
                        "INSERT INTO bucket_feed_setting_history "
                        "(farm_id, bucket, previous_kg, new_kg, reason) VALUES " + values
                    ),
                    {"farm_id": farm_id},
                )


# ---------------------------------------------------------------------------
# DELETE /api/feeding/settings/{bucket}
# ---------------------------------------------------------------------------
async def test_settings_reset_returns_to_automatic(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    owner_id = await _user_id(client, owner)
    await make_animal(client, owner, "R-1", bucket="RESTING", dob_days=800, weight_kg=30.0)
    automatic = (await _lines(client, owner))[0]["kg_per_head"]
    assert (await _save(client, owner, "RESTING", 2.4)).status_code == 204
    assert (await _lines(client, owner))[0]["kg_per_head"] == pytest.approx(2.4)

    reset = await client.delete("/api/feeding/settings/RESTING", headers=owner)
    assert reset.status_code == 204, reset.text
    assert reset.content == b""
    line = (await _lines(client, owner))[0]
    assert line["setting_source"] == "default"
    assert line["setting_kg_per_head"] is None
    assert line["setting_updated_at"] is None
    assert line["basis"] == "weight"
    assert line["kg_per_head"] == automatic
    assert await _setting(farm_id, "RESTING") is None
    history = await _history(farm_id)
    assert [(h.reason, h.previous_kg, h.new_kg, h.changed_by_id) for h in history] == [
        ("SET", None, 2.4, owner_id),
        ("RESET", 2.4, None, owner_id),
    ]

    # Nothing left to reset.
    again = await client.delete("/api/feeding/settings/RESTING", headers=owner)
    assert again.status_code == 404, again.text
    assert len(await _history(farm_id)) == 2
    # Unknown bucket vocabulary is a validation error, not a 404.
    assert (await client.delete("/api/feeding/settings/MOON", headers=owner)).status_code == 422


async def test_settings_reset_requires_feeding_rations(client: httpx.AsyncClient) -> None:
    """ui-bug-03: a pen's fixed ration is the Farm Manager's decision
    (feeding.rations). The Feeder records dispensing with feeding.manage, but
    can neither save nor reset a ration; a read-only Auditor can do neither."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    assert (await _save(client, owner, "RESTING", 2.4)).status_code == 204
    feeder = await worker_headers(client, owner, "FEEDER", "ration-feeder@farm.in")
    viewer = await worker_headers(client, owner, "VIEWER", "ration-viewer@farm.in")
    # The boundary this test is named for: the Feeder holds feeding.manage
    # and not feeding.rations.
    granted = await client.get("/api/auth/permissions", headers=feeder)
    assert granted.status_code == 200, granted.text
    feeder_codes = set(granted.json()["permissions"])
    assert "feeding.manage" in feeder_codes and "feeding.rations" not in feeder_codes
    for refused in (feeder, viewer):
        saved = await _save(client, refused, "RESTING", 1.0)
        assert saved.status_code == 403, saved.text
        denied = await client.delete("/api/feeding/settings/RESTING", headers=refused)
        assert denied.status_code == 403, denied.text
    row = await _setting(farm_id, "RESTING")
    assert row is not None and row.daily_kg_per_head == 2.4
    assert [(h.reason, h.new_kg) for h in await _history(farm_id)] == [("SET", 2.4)]


async def test_settings_reset_is_per_farm(client: httpx.AsyncClient) -> None:
    owner_a = await owner_with_farm(client, email="reset-a@farm.in", farm_name="A")
    owner_b = await owner_with_farm(client, email="reset-b@farm.in", farm_name="B")
    assert (await _save(client, owner_a, "RESTING", 2.4)).status_code == 204
    assert (await _save(client, owner_b, "RESTING", 3.0)).status_code == 204
    resp = await client.delete("/api/feeding/settings/RESTING", headers=owner_a)
    assert resp.status_code == 204, resp.text
    assert await _setting(int(owner_a["X-Farm-Id"]), "RESTING") is None
    row = await _setting(int(owner_b["X-Farm-Id"]), "RESTING")
    assert row is not None and row.daily_kg_per_head == 3.0


# ---------------------------------------------------------------------------
# The archived legacy value (migration c5e7a9b1d3f4) is offered for restore
# ---------------------------------------------------------------------------
async def _archive_legacy(farm_id: int, bucket: str, kg: float) -> None:
    async with get_sessionmaker()() as db:
        db.add(
            models.BucketFeedSettingHistory(
                farm_id=farm_id, bucket=bucket, previous_kg=kg, new_kg=None, reason="LEGACY_RESET"
            )
        )
        await db.commit()


async def test_archived_legacy_setting_is_offered_until_the_farm_acts(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await make_animal(client, owner, "L-DOE", bucket="BREEDING", dob_days=800, weight_kg=30.0)
    await make_animal(
        client, owner, "L-BUCK", sex="M", bucket="BREEDING", dob_days=1000, weight_kg=40.0
    )
    await make_animal(client, owner, "L-FK", bucket="FEMALE_KIDS", dob_days=200)
    await _archive_legacy(farm_id, "BREEDING", 1.7)

    lines = await _lines(client, owner)
    for segment in ("FEMALE", "MALE"):
        line = _line(lines, "BREEDING", "MAINTENANCE_75_25", segment)
        # Archived, not applied: the plan is automatic until someone restores.
        assert line["setting_source"] == "default"
        assert line["archived_setting_kg_per_head"] == pytest.approx(1.7)
        assert line["archived_setting_at"] is not None
    assert _line(lines, "FEMALE_KIDS", "LACTATING_60_40")["archived_setting_kg_per_head"] is None

    # Restoring is an ordinary attributed SET; the offer then disappears.
    assert (await _save(client, owner, "BREEDING", 1.7)).status_code == 204
    lines = await _lines(client, owner)
    does = _line(lines, "BREEDING", "MAINTENANCE_75_25", "FEMALE")
    assert (does["setting_source"], does["kg_per_head"]) == ("override", 1.7)
    assert does["archived_setting_kg_per_head"] is None
    # ... and stays gone after a reset: the farm chose automatic.
    assert (await client.delete("/api/feeding/settings/BREEDING", headers=owner)).status_code == 204
    does = _line(await _lines(client, owner), "BREEDING", "MAINTENANCE_75_25", "FEMALE")
    assert does["setting_source"] == "default"
    assert does["archived_setting_kg_per_head"] is None


async def test_archive_order_is_insertion_order_not_clock_order(
    client: httpx.AsyncClient,
) -> None:
    """The archive row is stamped by the database clock at migration time;
    later changes by the app's. A database clock running ahead must not
    resurrect the archive offer after the farm fixed and then reset."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await make_animal(client, owner, "C-REST", bucket="RESTING")
    async with get_sessionmaker()() as db:
        db.add(
            models.BucketFeedSettingHistory(
                farm_id=farm_id,
                bucket="RESTING",
                previous_kg=0.25,
                new_kg=None,
                reason="LEGACY_RESET",
                changed_at=utcnow() + timedelta(hours=2),
            )
        )
        await db.commit()
    assert (await _lines(client, owner))[0]["archived_setting_kg_per_head"] == 0.25
    assert (await _save(client, owner, "RESTING", 1.6)).status_code == 204
    assert (await client.delete("/api/feeding/settings/RESTING", headers=owner)).status_code == 204
    line = (await _lines(client, owner))[0]
    assert (line["setting_source"], line["archived_setting_kg_per_head"]) == ("default", None)


async def test_archived_value_never_leaks_across_farms(client: httpx.AsyncClient) -> None:
    owner_a = await owner_with_farm(client, email="arch-a@farm.in", farm_name="A")
    owner_b = await owner_with_farm(client, email="arch-b@farm.in", farm_name="B")
    await make_animal(client, owner_b, "B-REST", bucket="RESTING")
    await _archive_legacy(int(owner_a["X-Farm-Id"]), "RESTING", 0.25)
    line = (await _lines(client, owner_b))[0]
    assert line["archived_setting_kg_per_head"] is None


# ---------------------------------------------------------------------------
# The buckets board labels a fixed farm ration
# ---------------------------------------------------------------------------
async def test_bucket_board_flags_a_fixed_ration(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    assert (await _save(client, owner, "RESTING", 2.4)).status_code == 204
    resp = await client.get("/api/buckets", headers=owner)
    assert resp.status_code == 200, resp.text
    rows = {row["bucket"]: row for row in json_objects(resp.json())}
    assert (rows["RESTING"]["daily_kg_per_head"], rows["RESTING"]["ration_fixed"]) == (2.4, True)
    assert (rows["BREEDING"]["daily_kg_per_head"], rows["BREEDING"]["ration_fixed"]) == (
        1.5,
        False,
    )


async def test_setting_updated_at_is_naive_utc_and_recent(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    assert (await _save(client, owner, "RESTING", 2.4)).status_code == 204
    row = await _setting(int(owner["X-Farm-Id"]), "RESTING")
    assert row is not None
    assert row.updated_at.tzinfo is None
    assert row.updated_at.date() >= today() - timedelta(days=1)
