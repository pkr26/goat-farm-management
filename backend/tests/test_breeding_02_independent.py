"""Independent tests for breeding-02 (be-breeding-kidding-2).

A buck's herd status is judged as of the service date: a buck sold, culled or
dead strictly AFTER a service can still have it entered late with its true
date and sire; a service on or after the day he left is refused with that
date. A departed buck's hold blocks such a service only when the hold was in
force on the service date. The candidate picker takes an ``as_of`` service
date bounded to the last maximum-gestation window.

Every case goes through the HTTP API except where a fixture needs a hold
placed at a pinned instant (audit actions are immutable, so the instant is
given at placement). Dates are offsets from the farm's own calendar day.
"""

from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import func, select

from app.db import get_sessionmaker
from app.models import Animal, BreedingRecord, MovementRestrictionAction
from app.services.breeding import is_buck_breeding_candidate, sire_in_herd_on
from app.services.health import place_movement_restriction
from app.utils import add_months, today, utcnow

from .conftest import owner_with_farm, provisioned_worker_login, register
from .type_helpers import JsonObject, json_object, json_objects

WORKER_PW = "workerpass123"
GENERIC_REFUSAL = "Doe or buck is not eligible for breeding"


def iso(d: date) -> str:
    return d.isoformat()


def left_detail(tag: str, left_on: date) -> str:
    return (
        f"{tag} left the herd on {left_on.isoformat()} — only services dated "
        "before that can be recorded"
    )


# ---------------------------------------------------------------------------
# Helpers (all through the API)
# ---------------------------------------------------------------------------
async def make_animal(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    tag: str,
    sex: str,
    bucket: str,
    **overrides: object,
) -> JsonObject:
    payload: dict[str, object] = {
        "tag_number": tag,
        "sex": sex,
        "source": "PURCHASED",
        "current_bucket": bucket,
        "historical_import_reason": "Existing-herd test fixture",
    } | overrides
    resp = await client.post("/api/animals", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def make_doe(
    client: httpx.AsyncClient, headers: dict[str, str], tag: str, *, on: date
) -> JsonObject:
    dob = on - timedelta(days=800)
    return await make_animal(
        client,
        headers,
        tag,
        "F",
        "FOUNDATION",
        date_of_birth=iso(dob),
        weight_kg=26.0,
        weight_date=iso(dob),
    )


async def make_buck(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    tag: str,
    *,
    on: date,
    **overrides: object,
) -> JsonObject:
    dob = on - timedelta(days=800)
    defaults: dict[str, object] = {
        "date_of_birth": iso(dob),
        "weight_kg": 30.0,
        "weight_date": iso(dob),
    }
    return await make_animal(client, headers, tag, "M", "BREEDING", **(defaults | overrides))


async def leave_herd(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    animal_id: int,
    status: str,
    on: date,
    **extra: object,
) -> JsonObject:
    resp = await client.post(
        f"/api/animals/{animal_id}/status",
        json={"new_status": status, "date": iso(on)} | extra,
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


async def post_breeding(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    doe_id: int,
    buck_id: int,
    on: date,
    extra_headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(
        "/api/breeding",
        json={"doe_id": doe_id, "buck_id": buck_id, "breeding_date": iso(on)},
        headers=headers | (extra_headers or {}),
    )


async def candidates(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    kind: str,
    **params: str | int,
) -> dict[str, Any]:
    resp = await client.get(
        "/api/breeding/candidates", params={"kind": kind, **params}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


async def candidate_ids(
    client: httpx.AsyncClient, headers: dict[str, str], kind: str, **params: str | int
) -> list[int]:
    page = await candidates(client, headers, kind, **params)
    return [row["id"] for row in page["candidates"]]


async def suspicion(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    animal_id: int,
    on: date,
    disease: str = "PPR concern",
) -> None:
    resp = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": "TREATMENT",
            "date": iso(on),
            "disease_target": disease,
            "suspected_scheduled_disease": True,
            # medicine-register: a suspicion recorded with no medicine given
            # (a treatment naming none would hold the buck 28 days).
            "no_medicine_given": True,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text


async def place_hold_at(animal_id: int, acted_at: datetime) -> None:
    """A hold with no health event, placed at a pinned naive-UTC instant."""
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, animal_id)
        assert row is not None
        place_movement_restriction(
            db,
            row,
            disease_target="PPR",
            restriction_reason="Regulatory movement hold",
            action_reference="Test fixture: hold placed at a pinned instant",
            acted_by_id=None,
            acted_at=acted_at,
        )
        await db.commit()


async def farm_with_timezone(
    client: httpx.AsyncClient, email: str, timezone_name: str
) -> dict[str, str]:
    headers = await register(client, email)
    resp = await client.post(
        "/api/auth/farms",
        json={"name": f"{timezone_name} farm", "timezone": timezone_name},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["timezone"] == timezone_name
    return headers | {"X-Farm-Id": str(resp.json()["id"])}


def naive_utc(local_day: date, local_time: time, timezone_name: str) -> datetime:
    instant = datetime.combine(local_day, local_time, tzinfo=ZoneInfo(timezone_name))
    return instant.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


async def all_tasks(client: httpx.AsyncClient, headers: dict[str, str]) -> list[JsonObject]:
    resp = await client.get("/api/tasks", headers=headers)
    assert resp.status_code == 200, resp.text
    tabs = resp.json()
    return json_objects(
        tabs["today"] + tabs["overdue"] + tabs["upcoming"] + tabs["awaiting"] + tabs["completed"]
    )


# ---------------------------------------------------------------------------
# The finding's scenario, end to end
# ---------------------------------------------------------------------------
async def test_finding_scenario_five_late_services_by_a_sold_rotation_buck(
    client: httpx.AsyncClient,
) -> None:
    """B-1 covers D-5..D-9 on five consecutive days, is sold six days after
    the last one as the rotation step, and the services are keyed in later
    with their true dates: every one is recorded against B-1."""
    headers = await owner_with_farm(client)
    now = today()
    buck = await make_buck(client, headers, "B-1", on=now)
    replacement = await make_buck(client, headers, "B-NEW", on=now)
    does = [await make_doe(client, headers, f"D-{n}", on=now) for n in range(5, 10)]
    service_days = [now - timedelta(days=19 - offset) for offset in range(5)]
    sold_on = now - timedelta(days=9)
    await leave_herd(client, headers, buck["id"], "SOLD", sold_on)

    # The picker lists B-1 for each service day, marked with the sale day,
    # and never for today.
    for day in service_days:
        page = await candidates(client, headers, "buck", as_of=iso(day))
        rows = {row["id"]: row for row in page["candidates"]}
        assert set(rows) == {buck["id"], replacement["id"]}
        assert rows[buck["id"]]["departed_on"] == iso(sold_on)
        assert rows[replacement["id"]]["departed_on"] is None
    assert await candidate_ids(client, headers, "buck") == [replacement["id"]]

    for doe, day in zip(does, service_days, strict=True):
        resp = await post_breeding(client, headers, doe["id"], buck["id"], day)
        assert resp.status_code == 201, resp.text
        record = json_object(resp.json())
        assert record["buck_id"] == buck["id"]
        assert record["buck_tag"] == "B-1"
        assert record["breeding_date"] == iso(day)
        assert record["outcome"] == "PENDING"

    # Each pregnancy reaches the scan workflow, and the does are in BREEDING.
    checks = [t for t in await all_tasks(client, headers) if t["category"] == "ULTRASOUND"]
    assert sorted(t["animal_id"] for t in checks) == sorted(d["id"] for d in does)
    for doe in does:
        resp = await client.get(f"/api/animals/{doe['id']}", headers=headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["animal"]["current_bucket"] == "BREEDING"
    # The buck stays sold, and the history lists him as the sire of all five.
    history = await client.get("/api/breeding", headers=headers)
    assert history.status_code == 200, history.text
    assert sorted(r["buck_tag"] for r in history.json()["records"]) == ["B-1"] * 5
    sold = await client.get(f"/api/animals/{buck['id']}", headers=headers)
    assert sold.json()["animal"]["status"] == "SOLD"


@pytest.mark.parametrize("status", ["SOLD", "DEAD", "CULLED"])
async def test_the_day_before_he_left_is_the_last_recordable_service_day(
    client: httpx.AsyncClient, status: str
) -> None:
    headers = await owner_with_farm(client)
    now = today()
    buck = await make_buck(client, headers, "B-1", on=now)
    doe_last_day = await make_doe(client, headers, "D-LAST", on=now)
    doe_exit_day = await make_doe(client, headers, "D-EXIT", on=now)
    left_on = now - timedelta(days=5)
    await leave_herd(client, headers, buck["id"], status, left_on)
    day_before = left_on - timedelta(days=1)

    assert buck["id"] in await candidate_ids(client, headers, "buck", as_of=iso(day_before))
    assert buck["id"] not in await candidate_ids(client, headers, "buck", as_of=iso(left_on))

    exit_day = await post_breeding(client, headers, doe_exit_day["id"], buck["id"], left_on)
    assert exit_day.status_code == 400, exit_day.text
    assert exit_day.json()["detail"] == left_detail("B-1", left_on)

    accepted = await post_breeding(client, headers, doe_last_day["id"], buck["id"], day_before)
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["buck_id"] == buck["id"]


async def test_explicit_as_of_today_matches_the_default_picker(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    now = today()
    active = await make_buck(client, headers, "B-ACTIVE", on=now)
    sold_today = await make_buck(client, headers, "B-TODAY", on=now)
    await leave_herd(client, headers, sold_today["id"], "SOLD", now)

    default = await candidates(client, headers, "buck")
    explicit = await candidates(client, headers, "buck", as_of=iso(now))
    assert default == explicit
    assert [row["id"] for row in explicit["candidates"]] == [active["id"]]
    assert explicit["candidates"][0]["departed_on"] is None


async def test_as_of_search_and_count_include_a_since_dead_buck(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    now = today()
    dead = await make_buck(client, headers, "RAM-DEAD", on=now)
    await make_buck(client, headers, "B-OTHER", on=now)
    died_on = now - timedelta(days=3)
    await leave_herd(client, headers, dead["id"], "DEAD", died_on)
    service_day = now - timedelta(days=4)

    page = await candidates(client, headers, "buck", as_of=iso(service_day), q="RAM")
    assert page["total"] == 1
    assert [(r["id"], r["departed_on"]) for r in page["candidates"]] == [(dead["id"], iso(died_on))]
    everyone = await candidates(client, headers, "buck", as_of=iso(service_day), limit=1)
    assert everyone["total"] == 2
    assert len(everyone["candidates"]) == 1


async def test_as_of_accepts_the_oldest_day_and_rejects_malformed_values(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    now = today()
    await make_buck(client, headers, "B-1", on=now)
    oldest = await candidates(client, headers, "buck", as_of=iso(now - timedelta(days=200)))
    assert oldest["total"] == 1
    for bad in ("2026-13-01", "not-a-date", ""):
        resp = await client.get(
            "/api/breeding/candidates",
            params={"kind": "buck", "as_of": bad},
            headers=headers,
        )
        assert resp.status_code == 422, (bad, resp.text)


# ---------------------------------------------------------------------------
# Age and weight are judged on the service date for a departed buck too
# ---------------------------------------------------------------------------
async def test_departed_buck_under_age_on_the_service_date_stays_refused(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    now = today()
    # He turned 12 months five days ago; culled two days ago.
    came_of_age = now - timedelta(days=5)
    buck = await make_buck(
        client,
        headers,
        "B-YOUNG",
        on=now,
        date_of_birth=iso(add_months(came_of_age, -12)),
        weight_date=iso(came_of_age),
    )
    doe_early = await make_doe(client, headers, "D-EARLY", on=now)
    doe_ok = await make_doe(client, headers, "D-OK", on=now)
    await leave_herd(client, headers, buck["id"], "CULLED", now - timedelta(days=2))

    too_young_day = now - timedelta(days=10)
    assert await candidate_ids(client, headers, "buck", as_of=iso(too_young_day)) == []
    refused = await post_breeding(client, headers, doe_early["id"], buck["id"], too_young_day)
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == GENERIC_REFUSAL

    of_age_day = came_of_age
    assert await candidate_ids(client, headers, "buck", as_of=iso(of_age_day)) == [buck["id"]]
    accepted = await post_breeding(client, headers, doe_ok["id"], buck["id"], of_age_day)
    assert accepted.status_code == 201, accepted.text


async def test_departed_buck_too_light_on_the_service_date_stays_refused(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    now = today()
    buck = await make_buck(
        client, headers, "B-LIGHT", on=now, weight_date=iso(now - timedelta(days=8))
    )
    light = await client.post(
        f"/api/animals/{buck['id']}/weight",
        json={"weight_kg": 22.0, "date": iso(now - timedelta(days=30))},
        headers=headers,
    )
    assert light.status_code == 201, light.text
    doe_early = await make_doe(client, headers, "D-EARLY", on=now)
    doe_ok = await make_doe(client, headers, "D-OK", on=now)
    await leave_herd(client, headers, buck["id"], "DEAD", now - timedelta(days=2))

    light_day = now - timedelta(days=10)
    assert await candidate_ids(client, headers, "buck", as_of=iso(light_day)) == []
    refused = await post_breeding(client, headers, doe_early["id"], buck["id"], light_day)
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == GENERIC_REFUSAL

    heavy_day = now - timedelta(days=7)
    page = await candidates(client, headers, "buck", as_of=iso(heavy_day))
    assert [(r["id"], r["latest_weight_kg"]) for r in page["candidates"]] == [(buck["id"], 30.0)]
    accepted = await post_breeding(client, headers, doe_ok["id"], buck["id"], heavy_day)
    assert accepted.status_code == 201, accepted.text


# ---------------------------------------------------------------------------
# Holds on a departed buck
# ---------------------------------------------------------------------------
async def test_hold_superseded_by_the_death_record_still_blocks_services_inside_it(
    client: httpx.AsyncClient,
) -> None:
    """A PPR suspicion dated ten days ago put B-1 under hold. He served D-1
    three days later, then died of it, and the death record ticked the
    scheduled-disease suspicion again (which opens a new hold episode on top
    of the uncleared one). He was under an uncleared hold on the service day,
    so the late-entered service must stay refused, as it is when the death
    record does not repeat the suspicion."""
    headers = await owner_with_farm(client)
    now = today()
    buck = await make_buck(client, headers, "B-1", on=now)
    doe = await make_doe(client, headers, "D-1", on=now)
    await suspicion(client, headers, buck["id"], now - timedelta(days=10))
    await leave_herd(
        client,
        headers,
        buck["id"],
        "DEAD",
        now - timedelta(days=2),
        suspected_scheduled_disease=True,
        suspected_disease="PPR",
    )
    during_hold = now - timedelta(days=7)

    listed = await candidate_ids(client, headers, "buck", as_of=iso(during_hold))
    resp = await post_breeding(client, headers, doe["id"], buck["id"], during_hold)
    assert (listed, resp.status_code) == ([], 400), resp.text
    assert resp.json()["detail"] == GENERIC_REFUSAL


async def test_control_hold_dated_before_the_service_blocks_when_death_does_not_repeat_it(
    client: httpx.AsyncClient,
) -> None:
    """The same buck and dates as the superseded case, but the death record
    does not tick the suspicion again: the service inside the hold is
    refused. Only the repeated suspicion differs between the two cases."""
    headers = await owner_with_farm(client)
    now = today()
    buck = await make_buck(client, headers, "B-1", on=now)
    doe = await make_doe(client, headers, "D-1", on=now)
    await suspicion(client, headers, buck["id"], now - timedelta(days=10))
    await leave_herd(client, headers, buck["id"], "DEAD", now - timedelta(days=2))
    during_hold = now - timedelta(days=7)

    listed = await candidate_ids(client, headers, "buck", as_of=iso(during_hold))
    resp = await post_breeding(client, headers, doe["id"], buck["id"], during_hold)
    assert (listed, resp.status_code) == ([], 400), resp.text
    assert resp.json()["detail"] == GENERIC_REFUSAL


async def test_second_suspicion_while_on_hold_does_not_reopen_services_inside_the_first(
    client: httpx.AsyncClient,
) -> None:
    """Hold placed (keyed in) ten days ago and never cleared; a second
    suspicion recorded four days ago opens a new episode on top of it; the
    buck dies today. A service seven days ago fell inside the first,
    still-uncleared hold and must stay refused."""
    headers = await owner_with_farm(client)
    now = today()
    buck = await make_buck(client, headers, "B-1", on=now)
    doe = await make_doe(client, headers, "D-1", on=now)
    await place_hold_at(buck["id"], utcnow() - timedelta(days=10))
    await suspicion(client, headers, buck["id"], now - timedelta(days=4), "Brucellosis concern")
    await leave_herd(client, headers, buck["id"], "DEAD", now)
    during_hold = now - timedelta(days=7)

    async with get_sessionmaker()() as db:
        versions = (
            await db.execute(
                select(func.count())
                .select_from(MovementRestrictionAction)
                .where(
                    MovementRestrictionAction.animal_id == buck["id"],
                    MovementRestrictionAction.action == "PLACED",
                )
            )
        ).scalar_one()
    assert versions == 2  # two uncleared placements, one continuous hold

    listed = await candidate_ids(client, headers, "buck", as_of=iso(during_hold))
    resp = await post_breeding(client, headers, doe["id"], buck["id"], during_hold)
    assert (listed, resp.status_code) == ([], 400), resp.text
    assert resp.json()["detail"] == GENERIC_REFUSAL


async def test_hold_keyed_in_the_farm_evening_of_the_service_day_blocks(
    client: httpx.AsyncClient,
) -> None:
    """Asia/Kolkata: a hold keyed in at 22:30 IST on the service day is on
    that farm day (17:00 UTC), so it blocks; one keyed in at 01:00 IST the
    next morning (19:30 UTC the same UTC day) began after it and does not."""
    tz = "Asia/Kolkata"
    headers = await owner_with_farm(client)
    now = today(tz)
    service_day = now - timedelta(days=5)
    blocked = await make_buck(client, headers, "B-EVENING", on=now)
    clear = await make_buck(client, headers, "B-MORNING", on=now)
    doe_a = await make_doe(client, headers, "D-A", on=now)
    doe_b = await make_doe(client, headers, "D-B", on=now)
    await place_hold_at(blocked["id"], naive_utc(service_day, time(22, 30), tz))
    await place_hold_at(clear["id"], naive_utc(service_day + timedelta(days=1), time(1, 0), tz))
    await leave_herd(client, headers, blocked["id"], "DEAD", now)
    await leave_herd(client, headers, clear["id"], "DEAD", now)

    assert await candidate_ids(client, headers, "buck", as_of=iso(service_day)) == [clear["id"]]
    refused = await post_breeding(client, headers, doe_a["id"], blocked["id"], service_day)
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == GENERIC_REFUSAL
    accepted = await post_breeding(client, headers, doe_b["id"], clear["id"], service_day)
    assert accepted.status_code == 201, accepted.text


async def test_hold_day_boundary_follows_a_farm_west_of_utc(
    client: httpx.AsyncClient,
) -> None:
    """America/Los_Angeles (UTC-8 in winter, UTC-7 in summer): a hold keyed
    in at 22:00 local on the service day is the next UTC day but still that
    farm day, so it blocks; 01:00 local the next day does not."""
    tz = "America/Los_Angeles"
    headers = await farm_with_timezone(client, "west@farm.in", tz)
    now = today(tz)
    service_day = now - timedelta(days=5)
    blocked = await make_buck(client, headers, "B-LATE", on=now)
    clear = await make_buck(client, headers, "B-NEXT", on=now)
    doe_a = await make_doe(client, headers, "D-A", on=now)
    doe_b = await make_doe(client, headers, "D-B", on=now)
    await place_hold_at(blocked["id"], naive_utc(service_day, time(22, 0), tz))
    await place_hold_at(clear["id"], naive_utc(service_day + timedelta(days=1), time(1, 0), tz))
    await leave_herd(client, headers, blocked["id"], "DEAD", now)
    await leave_herd(client, headers, clear["id"], "DEAD", now)

    assert await candidate_ids(client, headers, "buck", as_of=iso(service_day)) == [clear["id"]]
    refused = await post_breeding(client, headers, doe_a["id"], blocked["id"], service_day)
    assert refused.status_code == 400, refused.text
    accepted = await post_breeding(client, headers, doe_b["id"], clear["id"], service_day)
    assert accepted.status_code == 201, accepted.text


async def test_cleared_hold_then_sale_records_services_and_lists_him(
    client: httpx.AsyncClient,
) -> None:
    """Sale needs the hold cleared first, so a sold buck carries no hold:
    his services after the clearance are recordable and listed."""
    owner = await owner_with_farm(client)
    now = today()
    buck = await make_buck(client, owner, "B-1", on=now)
    doe = await make_doe(client, owner, "D-1", on=now)
    await suspicion(client, owner, buck["id"], now - timedelta(days=20))
    current = await client.get(f"/api/health/restrictions/{buck['id']}", headers=owner)
    assert current.status_code == 200, current.text
    version = current.json()["restriction_version"]
    cleared = await client.post(
        f"/api/health/restrictions/{buck['id']}/clear",
        json={
            "expected_restriction_version": version,
            "clearance_reference": "Vet clearance VC-1",
        },
        headers=owner,
    )
    assert cleared.status_code == 204, cleared.text
    await leave_herd(client, owner, buck["id"], "SOLD", now - timedelta(days=3))
    service_day = now - timedelta(days=6)
    assert await candidate_ids(client, owner, "buck", as_of=iso(service_day)) == [buck["id"]]
    resp = await post_breeding(client, owner, doe["id"], buck["id"], service_day)
    assert resp.status_code == 201, resp.text


# ---------------------------------------------------------------------------
# Tenancy, permissions and idempotency
# ---------------------------------------------------------------------------
async def test_another_farms_departed_buck_is_not_found_and_never_named(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client, "a@farm.in", "Farm A")
    owner_b = await owner_with_farm(client, "b@farm.in", "Farm B")
    now = today()
    buck_a = await make_buck(client, owner_a, "SECRET-B1", on=now)
    await leave_herd(client, owner_a, buck_a["id"], "SOLD", now - timedelta(days=5))
    doe_b = await make_doe(client, owner_b, "D-B", on=now)

    for service_day in (now - timedelta(days=10), now - timedelta(days=2)):
        resp = await post_breeding(client, owner_b, doe_b["id"], buck_a["id"], service_day)
        assert resp.status_code == 404, resp.text
        assert "SECRET-B1" not in resp.text
    as_of = iso(now - timedelta(days=10))
    assert await candidate_ids(client, owner_b, "buck", as_of=as_of) == []
    assert await candidate_ids(client, owner_a, "buck", as_of=as_of) == [buck_a["id"]]


async def test_as_of_candidates_need_breeding_manage(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    now = today()
    buck = await make_buck(client, owner, "B-1", on=now)
    await leave_herd(client, owner, buck["id"], "SOLD", now - timedelta(days=5))
    role = await client.post(
        "/api/team/roles",
        json={"name": "Breeding Reader", "permissions": ["breeding.view"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    worker = await client.post(
        "/api/team/workers",
        json={
            "name": "Reader",
            "email": "reader@farm.in",
            "password": WORKER_PW,
            "role_id": role.json()["id"],
        },
        headers=owner,
    )
    assert worker.status_code == 201, worker.text
    reader, _ = await provisioned_worker_login(client, "reader@farm.in", WORKER_PW)
    reader = reader | {"X-Farm-Id": owner["X-Farm-Id"]}

    resp = await client.get(
        "/api/breeding/candidates",
        params={"kind": "buck", "as_of": iso(now - timedelta(days=10))},
        headers=reader,
    )
    assert resp.status_code == 403, resp.text
    assert "B-1" not in resp.text


async def test_farm_manager_can_enter_a_departed_bucks_late_service(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    now = today()
    buck = await make_buck(client, owner, "B-1", on=now)
    doe = await make_doe(client, owner, "D-1", on=now)
    await leave_herd(client, owner, buck["id"], "SOLD", now - timedelta(days=5))
    team = await client.get("/api/team", headers=owner)
    assert team.status_code == 200, team.text
    role_id = next(r["id"] for r in team.json()["roles"] if r["code"] == "MANAGER")
    worker = await client.post(
        "/api/team/workers",
        json={
            "name": "Manager",
            "email": "manager@farm.in",
            "password": WORKER_PW,
            "role_id": role_id,
        },
        headers=owner,
    )
    assert worker.status_code == 201, worker.text
    manager, _ = await provisioned_worker_login(client, "manager@farm.in", WORKER_PW)
    manager = manager | {"X-Farm-Id": owner["X-Farm-Id"]}
    service_day = now - timedelta(days=8)

    assert await candidate_ids(client, manager, "buck", as_of=iso(service_day)) == [buck["id"]]
    resp = await post_breeding(client, manager, doe["id"], buck["id"], service_day)
    assert resp.status_code == 201, resp.text
    assert resp.json()["buck_tag"] == "B-1"


async def test_replayed_late_entry_for_a_departed_buck_records_one_service(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    now = today()
    buck = await make_buck(client, headers, "B-1", on=now)
    doe = await make_doe(client, headers, "D-1", on=now)
    await leave_herd(client, headers, buck["id"], "DEAD", now - timedelta(days=4))
    service_day = now - timedelta(days=6)
    key = {"Idempotency-Key": "breeding-02-independent-replay-1"}

    first = await post_breeding(client, headers, doe["id"], buck["id"], service_day, key)
    second = await post_breeding(client, headers, doe["id"], buck["id"], service_day, key)
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert second.json()["id"] == first.json()["id"]
    # A fresh submission of the same service is refused (the doe is bred).
    third = await post_breeding(client, headers, doe["id"], buck["id"], service_day)
    assert third.status_code in (400, 409), third.text
    async with get_sessionmaker()() as db:
        count = (
            await db.execute(
                select(func.count())
                .select_from(BreedingRecord)
                .where(BreedingRecord.buck_id == buck["id"])
            )
        ).scalar_one()
    assert count == 1


async def test_departed_doe_named_as_the_buck_gets_the_generic_refusal(
    client: httpx.AsyncClient,
) -> None:
    """The departed-sire sentence is about bucks: a sold female passed as the
    sire gets the generic refusal, never 'left the herd'."""
    headers = await owner_with_farm(client)
    now = today()
    doe = await make_doe(client, headers, "D-1", on=now)
    sold_female = await make_doe(client, headers, "D-SOLD", on=now)
    await leave_herd(client, headers, sold_female["id"], "SOLD", now - timedelta(days=5))
    resp = await post_breeding(
        client, headers, doe["id"], sold_female["id"], now - timedelta(days=2)
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == GENERIC_REFUSAL


# ---------------------------------------------------------------------------
# Downstream: scan and kidding of a dead buck's late-entered service
# ---------------------------------------------------------------------------
async def test_kids_of_a_dead_bucks_late_entered_service_carry_him_as_sire(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    now = today()
    buck = await make_buck(client, headers, "B-1", on=now)
    doe = await make_doe(client, headers, "D-1", on=now)
    await leave_herd(client, headers, buck["id"], "DEAD", now - timedelta(days=120))
    service_day = now - timedelta(days=152)
    assert buck["id"] in await candidate_ids(client, headers, "buck", as_of=iso(service_day))
    created = await post_breeding(client, headers, doe["id"], buck["id"], service_day)
    assert created.status_code == 201, created.text
    br = json_object(created.json())
    scan = await client.post(
        f"/api/breeding/{br['id']}/ultrasound",
        json={"pregnant": True, "kid_count": 2, "date": br["ultrasound_date"]},
        headers=headers,
    )
    assert scan.status_code == 200, scan.text
    expected = json_object(scan.json())["expected_kidding_date"]
    kidding = await client.post(
        "/api/kidding",
        json={
            "breeding_record_id": br["id"],
            "date": expected,
            "ease": "NORMAL",
            "kids": [{"sex": "M"}, {"sex": "F"}],
        },
        headers=headers,
    )
    assert kidding.status_code == 201, kidding.text
    kid_ids = [kid["animal_id"] for kid in kidding.json()["kids"]]
    assert len(kid_ids) == 2
    for kid_id in kid_ids:
        resp = await client.get(f"/api/animals/{kid_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["animal"]["sire_id"] == buck["id"]
        assert resp.json()["animal"]["dam_id"] == doe["id"]


# ---------------------------------------------------------------------------
# The canonical predicate (pure)
# ---------------------------------------------------------------------------
def _buck(status: str, status_date: date | None, *, on_hold: bool) -> Animal:
    return Animal(
        tag_number="B-PURE",
        sex="M",
        source="PURCHASED",
        status=status,
        status_date=status_date,
        current_bucket="BREEDING",
        date_of_birth=date(2024, 1, 1),
        movement_restricted=on_hold,
        suspected_scheduled_disease=False,
    )


SERVICE_DAY = date(2026, 11, 10)


@pytest.mark.parametrize(
    ("status", "status_date", "on_hold", "hold_after", "expected"),
    [
        # An active buck's current hold blocks whatever the placement date.
        ("ACTIVE", None, True, True, False),
        ("ACTIVE", None, True, False, False),
        ("ACTIVE", None, False, False, True),
        # A departed buck's hold blocks only when it began by the service day.
        ("DEAD", date(2026, 11, 11), True, True, True),
        ("DEAD", date(2026, 11, 11), True, False, False),
        # Never in the herd on the day: no hold fact rescues him.
        ("DEAD", date(2026, 11, 10), True, True, False),
        ("DEAD", date(2026, 11, 10), False, False, False),
        ("SOLD", date(2026, 11, 9), False, False, False),
        # Far-later exit, no hold.
        ("CULLED", date(2027, 1, 1), False, False, True),
    ],
    ids=[
        "active-hold-after",
        "active-hold-before",
        "active-clear",
        "dead-later-hold-after",
        "dead-later-hold-before",
        "dead-same-day-hold-after",
        "dead-same-day-clear",
        "sold-before",
        "culled-much-later",
    ],
)
def test_sire_predicate_combines_herd_status_and_hold_on_the_service_day(
    status: str, status_date: date | None, on_hold: bool, hold_after: bool, expected: bool
) -> None:
    buck = _buck(status, status_date, on_hold=on_hold)
    assert (
        is_buck_breeding_candidate(
            buck,
            latest_weight_kg=30.0,
            reference_date=SERVICE_DAY,
            hold_placed_after_reference=hold_after,
        )
        is expected
    )


def test_sire_in_herd_on_never_admits_an_unknown_status() -> None:
    buck = _buck("TRANSFERRED", date(2027, 1, 1), on_hold=False)
    assert sire_in_herd_on(buck, SERVICE_DAY) is False
    no_date = _buck("SOLD", None, on_hold=False)
    assert sire_in_herd_on(no_date, SERVICE_DAY) is False


# ---------------------------------------------------------------------------
# Round 2: the uncleared hold judged over every episode, picker and POST agree
# ---------------------------------------------------------------------------
async def test_picker_and_post_agree_on_every_day_of_a_dead_bucks_three_episode_hold(
    client: httpx.AsyncClient,
) -> None:
    """B-1's hold was keyed in 30 days ago with no health event (episode 1).
    A suspicion recorded today but dated 35 days ago (the vet's notes put the
    first signs then) opens episode 2 on top of it, and his death five days
    ago ticks the suspicion again (episode 3). Nothing was cleared, so the
    hold began on the earliest of those days: 35 days ago, set by a LATER
    episode's event date. For every service day the picker lists him exactly
    when the POST records the service."""
    headers = await owner_with_farm(client)
    now = today()
    buck = await make_buck(client, headers, "B-1", on=now)
    await place_hold_at(buck["id"], utcnow() - timedelta(days=30))
    await suspicion(client, headers, buck["id"], now - timedelta(days=35))
    died_on = now - timedelta(days=5)
    await leave_herd(
        client,
        headers,
        buck["id"],
        "DEAD",
        died_on,
        suspected_scheduled_disease=True,
        suspected_disease="PPR",
    )
    async with get_sessionmaker()() as db:
        placed = (
            await db.execute(
                select(MovementRestrictionAction.restriction_version)
                .where(
                    MovementRestrictionAction.animal_id == buck["id"],
                    MovementRestrictionAction.action == "PLACED",
                )
                .order_by(MovementRestrictionAction.restriction_version)
            )
        ).scalars()
        assert list(placed) == [1, 2, 3]

    # offset in days -> expected outcome ("ok", "hold" or "left")
    grid = {40: "ok", 36: "ok", 35: "hold", 33: "hold", 30: "hold", 6: "hold", 5: "left", 2: "left"}
    outcomes: dict[int, tuple[bool, str]] = {}
    for offset in grid:
        day = now - timedelta(days=offset)
        page = await candidates(client, headers, "buck", as_of=iso(day))
        listed = {row["id"]: row["departed_on"] for row in page["candidates"]}
        doe = await make_doe(client, headers, f"D-{offset}", on=now)
        resp = await post_breeding(client, headers, doe["id"], buck["id"], day)
        if resp.status_code == 201:
            outcome = "ok"
        elif resp.json()["detail"] == left_detail("B-1", died_on):
            outcome = "left"
        else:
            assert resp.json()["detail"] == GENERIC_REFUSAL, resp.text
            outcome = "hold"
        outcomes[offset] = (buck["id"] in listed, outcome)
        if buck["id"] in listed:
            assert listed[buck["id"]] == iso(died_on)
    assert outcomes == {offset: (want == "ok", want) for offset, want in grid.items()}


async def test_mixed_buck_page_lists_and_counts_only_bucks_fit_on_the_service_day(
    client: httpx.AsyncClient,
) -> None:
    """Seven bucks, one service day eight days ago. Listed: the active buck,
    one dead three days ago with only the death-record suspicion, and one sold
    four days ago. Not listed: an active buck under a current hold, a dead
    buck whose suspicion was dated before the service, one culled on the
    service day and one sold the day before it. Count, pages, search and
    every POST agree; the history's availability counts still describe today."""
    headers = await owner_with_farm(client)
    now = today()
    service_day = now - timedelta(days=8)
    tags = ["A-ACTIVE", "A-HELD", "D-HOLD", "D-TICK", "S-SOLD", "C-SAME", "S-EARLY"]
    bucks = {tag: await make_buck(client, headers, tag, on=now) for tag in tags}
    await suspicion(client, headers, bucks["A-HELD"]["id"], now - timedelta(days=1))
    await suspicion(client, headers, bucks["D-HOLD"]["id"], now - timedelta(days=12))
    await leave_herd(client, headers, bucks["D-HOLD"]["id"], "DEAD", now - timedelta(days=2))
    await leave_herd(
        client,
        headers,
        bucks["D-TICK"]["id"],
        "DEAD",
        now - timedelta(days=3),
        suspected_scheduled_disease=True,
        suspected_disease="Anthrax",
    )
    await leave_herd(client, headers, bucks["S-SOLD"]["id"], "SOLD", now - timedelta(days=4))
    await leave_herd(client, headers, bucks["C-SAME"]["id"], "CULLED", service_day)
    await leave_herd(client, headers, bucks["S-EARLY"]["id"], "SOLD", now - timedelta(days=9))

    expected = ["A-ACTIVE", "D-TICK", "S-SOLD"]
    page = await candidates(client, headers, "buck", as_of=iso(service_day))
    assert page["total"] == 3
    assert [row["tag_number"] for row in page["candidates"]] == expected
    assert [row["departed_on"] for row in page["candidates"]] == [
        None,
        iso(now - timedelta(days=3)),
        iso(now - timedelta(days=4)),
    ]
    first = await candidates(client, headers, "buck", as_of=iso(service_day), limit=2)
    rest = await candidates(client, headers, "buck", as_of=iso(service_day), limit=2, offset=2)
    assert (first["total"], rest["total"]) == (3, 3)
    assert [r["tag_number"] for r in first["candidates"] + rest["candidates"]] == expected
    searched = await candidates(client, headers, "buck", as_of=iso(service_day), q="D-")
    assert [r["tag_number"] for r in searched["candidates"]] == ["D-TICK"]
    assert searched["total"] == 1
    assert [r["tag_number"] for r in (await candidates(client, headers, "buck"))["candidates"]] == [
        "A-ACTIVE"
    ]
    history = await client.get("/api/breeding", headers=headers)
    assert history.status_code == 200, history.text
    assert history.json()["candidate_availability"]["eligible_buck_count"] == 1

    statuses: dict[str, tuple[int, str | None]] = {}
    for tag, buck in bucks.items():
        doe = await make_doe(client, headers, f"D-FOR-{tag}", on=now)
        resp = await post_breeding(client, headers, doe["id"], buck["id"], service_day)
        statuses[tag] = (
            resp.status_code,
            None if resp.status_code == 201 else resp.json()["detail"],
        )
    assert statuses == {
        "A-ACTIVE": (201, None),
        "A-HELD": (400, GENERIC_REFUSAL),
        "D-HOLD": (400, GENERIC_REFUSAL),
        "D-TICK": (201, None),
        "S-SOLD": (201, None),
        "C-SAME": (400, left_detail("C-SAME", service_day)),
        "S-EARLY": (400, left_detail("S-EARLY", now - timedelta(days=9))),
    }


@pytest.mark.parametrize("timezone_name", ["America/Los_Angeles", "Pacific/Kiritimati"])
async def test_as_of_window_and_late_entry_follow_the_farms_own_calendar(
    client: httpx.AsyncClient, timezone_name: str
) -> None:
    """The as_of window is the farm's own calendar, whether the farm's day is
    behind UTC (Los Angeles) or ahead of it (Kiritimati, UTC+14), and a buck
    sold yesterday on that calendar is listed and recordable for the day
    before."""
    headers = await farm_with_timezone(client, "tz@farm.in", timezone_name)
    farm_today = today(timezone_name)
    buck = await make_buck(client, headers, "B-1", on=farm_today)
    doe = await make_doe(client, headers, "D-1", on=farm_today)
    await leave_herd(client, headers, buck["id"], "SOLD", farm_today - timedelta(days=1))

    for offset, status in ((0, 200), (-1, 422), (200, 200), (201, 422)):
        resp = await client.get(
            "/api/breeding/candidates",
            params={"kind": "buck", "as_of": iso(farm_today - timedelta(days=offset))},
            headers=headers,
        )
        assert resp.status_code == status, (offset, resp.text)
    service_day = farm_today - timedelta(days=2)
    assert await candidate_ids(client, headers, "buck", as_of=iso(service_day)) == [buck["id"]]
    assert await candidate_ids(client, headers, "buck", as_of=iso(farm_today)) == []
    resp = await post_breeding(client, headers, doe["id"], buck["id"], service_day)
    assert resp.status_code == 201, resp.text


async def test_inbreeding_fence_still_guards_a_departed_sires_late_service(
    client: httpx.AsyncClient,
) -> None:
    """A dead sire's late-entered service runs the same kinship fence as any
    other: his own daughter is refused, an unrelated doe is recorded."""
    headers = await owner_with_farm(client)
    now = today()
    sire = await make_buck(client, headers, "B-SIRE", on=now)
    daughter = await make_doe(client, headers, "D-DAUGHTER", on=now)
    unrelated = await make_doe(client, headers, "D-OTHER", on=now)
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, daughter["id"])
        assert row is not None
        row.sire_id = sire["id"]
        await db.commit()
    await leave_herd(client, headers, sire["id"], "DEAD", now - timedelta(days=3))
    service_day = now - timedelta(days=6)

    kin = await post_breeding(client, headers, daughter["id"], sire["id"], service_day)
    assert kin.status_code == 409, kin.text
    assert "close kin" in kin.json()["detail"]
    ok = await post_breeding(client, headers, unrelated["id"], sire["id"], service_day)
    assert ok.status_code == 201, ok.text
    async with get_sessionmaker()() as db:
        count = (
            await db.execute(
                select(func.count())
                .select_from(BreedingRecord)
                .where(BreedingRecord.buck_id == sire["id"])
            )
        ).scalar_one()
    assert count == 1
