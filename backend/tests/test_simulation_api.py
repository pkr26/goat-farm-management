"""API tests for the simulation module: breed defaults, herd snapshot,
ad-hoc runs, RBAC, and scenario CRUD / run / compare.

Runs use small horizons (12 months) and tiny Monte Carlo counts to stay fast.
Assumption payloads come from GET /api/simulation/defaults (a complete valid
set) with selected fields overridden — the assumptions schema forbids extra
keys, so this doubles as a contract check on the defaults endpoint.
"""

import asyncio
import math
import threading
from collections.abc import Callable, Coroutine, Iterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Never
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import text

import app.api._run_limits as run_limits
import app.api.simulation as simulation_api
from app.api._run_limits import (
    _RUN_BUDGET_UNITS,
    _farm_run_lock,
    _farm_run_locks,
    _global_run_slots,
    _run_budget,
    _RunCostWindow,
    _user_run_locks,
    _with_run_limits,
)
from app.api.simulation import (
    _BREAK_EVEN_PASSES,
    _SENSITIVITY_PASSES,
    _run_cost,
)
from app.core.config import get_settings
from app.db import get_engine, get_sessionmaker
from app.models import (
    Animal,
    BreedingRecord,
    FeedInventory,
    KiddingRecord,
    KidEntry,
    Transaction,
)
from app.schemas.common import MAX_PAGE_OFFSET
from app.simulation import SimulationAssumptions
from app.simulation.market import bakrid_festival_months, meat_price_for_month
from app.simulation.results import SimulationResult

from .conftest import owner_with_farm, provisioned_worker_login
from .type_helpers import JsonObject, checked_out_connections, json_object

WORKER_PW = "workerpass123"


@pytest.fixture(autouse=True)
def _reset_in_process_run_state() -> Iterator[None]:
    """Order-robustness: the run budget window and per-farm run locks are
    MODULE-level in-process state. Charged units and held locks leaked
    between tests when the file ran as a whole (every test passed
    individually), so 31 tests failed on stale budgets/locks. Reset the
    existing objects in place — tests import ``_run_budget`` by reference, so
    rebinding the module attribute would disconnect them from the API's
    budget."""
    run_limits._run_budget.clear()
    run_limits._farm_run_locks.clear()
    yield
    run_limits._run_budget.clear()
    run_limits._farm_run_locks.clear()


# ---------------------------------------------------------------------------
# Helpers (mirroring test_team_extended patterns)
# ---------------------------------------------------------------------------
async def add_worker(
    client: httpx.AsyncClient, owner: dict[str, str], role_id: int, email: str
) -> httpx.Response:
    return await client.post(
        "/api/team/workers",
        json={"email": email, "role_id": role_id, "password": WORKER_PW, "name": "Worker"},
        headers=owner,
    )


async def worker_headers(
    client: httpx.AsyncClient, owner: dict[str, str], permissions: list[str], email: str
) -> dict[str, Any]:
    """Worker with a custom role holding exactly `permissions`, on owner's farm."""
    resp = await client.post(
        "/api/team/roles", json={"name": f"Role {email}", "permissions": permissions}, headers=owner
    )
    assert resp.status_code == 201, resp.text
    role_id = resp.json()["id"]
    resp = await add_worker(client, owner, role_id, email)
    assert resp.status_code == 201, resp.text
    headers, _user_id = await provisioned_worker_login(client, email, WORKER_PW)
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}


async def default_assumptions(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    resp = await client.get("/api/simulation/defaults", headers=headers)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


async def create_scenario(
    client: httpx.AsyncClient, headers: dict[str, str], name: str, assumptions: JsonObject
) -> dict[str, Any]:
    resp = await client.post(
        "/api/simulation/scenarios",
        json={"name": name, "assumptions": assumptions},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def make_animal(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    tag: str,
    sex: str,
    dob_days: int | None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "tag_number": tag,
        "sex": sex,
        "source": "PURCHASED",
        "current_bucket": "BREEDING",
    }
    if dob_days is not None:
        payload["date_of_birth"] = (date.today() - timedelta(days=dob_days)).isoformat()
    resp = await client.post("/api/animals", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def make_historical_animal(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    tag: str,
    sex: str,
    purchase_price: float | None,
    weight_kg: float,
) -> dict[str, Any]:
    purchased_on = date.today() - timedelta(days=400)
    resp = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": sex,
            "source": "PURCHASED",
            "current_bucket": "BREEDING",
            "date_of_birth": (date.today() - timedelta(days=800)).isoformat(),
            "purchase_date": purchased_on.isoformat(),
            "purchase_price": purchase_price,
            "weight_kg": weight_kg,
            "weight_date": date.today().isoformat(),
            "historical_import_reason": "Simulation calibration integration fixture",
        },
        # The priced create books money and needs the key (P2-1, 2026-09-20
        # audit).
        headers={**headers, "Idempotency-Key": f"calibration-fixture-{uuid4()}"},
    )
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


# ---------------------------------------------------------------------------
# Defaults endpoints
# ---------------------------------------------------------------------------
async def test_defaults_known_breed(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assert assumptions["meta"]["horizon_months"] == 120
    assert assumptions["herd"]["does"] == 50
    resp = await client.get("/api/simulation/defaults", params={"breed": "sirohi"}, headers=headers)
    assert resp.status_code == 200
    # Meat-mode presets carry the surplus-milk side-line at its zero default.
    assert resp.json()["sales"]["milk_sale_litres_per_doe_day"] == 0.0
    # Retired dairy keys are gone from the documented schema.
    assert "lactation_milk_litres" not in resp.json()["sales"]
    resp = await client.get(
        "/api/simulation/defaults",
        params={"breed": "osmanabadi", "system": "semi_intensive"},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["feed"]["grazing_dm_fraction"] == 0.3


async def test_defaults_unknown_breed_400(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    resp = await client.get("/api/simulation/defaults", params={"breed": "merino"}, headers=headers)
    assert resp.status_code == 400


@pytest.mark.usefixtures("defaults_in_august_2026")
async def test_defaults_say_which_start_month_their_bakrid_list_was_derived_for(
    client: httpx.AsyncClient,
) -> None:
    """planning-01: the defaults' festival list counts from their own start
    month, the anchor says so, which lets the server derive the list again
    wherever the start month moves. The defaults start in the farm's current
    month (ui-bug-11; test_ui_bug_11_defaults_start_month.py), so the clock is
    frozen in August 2026, the presets' own start: Bakrid 17 May 2027 is
    month 10."""
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assert assumptions["meta"]["start_year_month"] == "2026-08"
    assert assumptions["sales"]["festival_sale_months"] == bakrid_festival_months("2026-08", 120)
    assert assumptions["sales"]["festival_months_anchor"] == "2026-08"


async def test_run_echo_carries_the_bakrid_calendar_of_the_runs_own_start(
    client: httpx.AsyncClient,
) -> None:
    """be-simulation-economics-1: the editor (or the Planner) moves the start
    month and sends the defaults' list unchanged. The run must price the
    Bakrid months of its own start: from 2026-11, May 2027 is month 7, and its
    price carries the +35% uplift while Aug 2027 (month 10, the preset's
    month) does not."""
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["start_year_month"] = "2026-11"
    assumptions["meta"]["horizon_months"] = 24
    resp = await client.post(
        "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    echo = body["executed_assumptions"]["sales"]
    assert echo["festival_sale_months"] == bakrid_festival_months("2026-11", 24) == [7, 19]
    assert echo["festival_months_anchor"] == "2026-11"

    sales = SimulationAssumptions.model_validate(body["executed_assumptions"]).sales
    months = {row["month"]: row for row in body["months"]}
    uplift = 1.0 + sales.eid_price_uplift
    for month, calendar_month, festival in ((7, 5, True), (10, 8, False)):
        assert months[month]["calendar_month"] == calendar_month
        base = meat_price_for_month(
            sales.model_copy(update={"festival_sale_months": []}),
            simulation_month=month,
            calendar_month=calendar_month,
        )
        expected = base * uplift if festival else base
        assert months[month]["meat_price_per_kg"] == pytest.approx(expected)


async def test_run_tolerates_retired_dairy_fields(client: httpx.AsyncClient) -> None:
    """Payloads from older frontends / stored scenarios may still carry the
    retired dairy keys; they are stripped, not rejected. A genuinely unknown
    key still 422s."""
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 12  # cheap run
    assumptions["sales"]["lactation_milk_litres"] = 110.0
    assumptions["sales"]["milk_curve_shape"] = "wood"
    assumptions["sales"]["milk_price_per_kg_fat"] = 850.0
    assumptions["reproduction"]["sexed_semen_services"] = 2
    resp = await client.post(
        "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    # The retired dairy values must not leak milk revenue into the meat run.
    assert all(month["milk_revenue"] == 0.0 for month in resp.json()["months"])

    assumptions["sales"]["not_a_real_field"] = 1.0
    resp = await client.post(
        "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
    )
    assert resp.status_code == 422


async def test_defaults_breeds_list(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    resp = await client.get("/api/simulation/defaults/breeds", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert set(body["breeds"]) == {
        "osmanabadi",
        "sirohi",
        "barbari",
        "jamunapari",
        "beetal",
        "black_bengal",
        "boer_cross",
    }
    assert body["systems"] == ["stall_fed", "semi_intensive"]


# ---------------------------------------------------------------------------
# Herd snapshot
# ---------------------------------------------------------------------------
async def test_herd_snapshot_groups_active_animals(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "D-1", "F", 550)  # ~18 m -> doe
    await make_animal(client, headers, "D-2", "F", 400)  # ~13 m -> doe
    await make_animal(client, headers, "B-1", "M", None)  # unknown age -> buck
    await make_animal(client, headers, "K-1", "F", 30)  # 1 m -> f_kid
    await make_animal(client, headers, "W-1", "F", 120)  # ~4 m -> f_weaner
    await make_animal(client, headers, "G-1", "M", 240)  # ~8 m -> m_grower
    sold = await make_animal(client, headers, "S-1", "F", 550)
    resp = await client.post(
        f"/api/animals/{sold['id']}/status",
        # CULLED, not SOLD: make_animal's purchased rows sit in QUARANTINE,
        # and quarantined stock cannot be sold into the food chain.
        json={"new_status": "CULLED"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text

    resp = await client.get("/api/simulation/herd-snapshot", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "does": 2,
        "bucks": 1,
        "f_kids": 1,
        "f_weaners": 1,
        "f_growers": 0,
        "m_kids": 0,
        "m_weaners": 0,
        "m_growers": 1,
        "total_head": 6,
    }


# ---------------------------------------------------------------------------
# Ad-hoc run
# ---------------------------------------------------------------------------
async def test_run_roundtrip(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 12
    assumptions["risk"]["monte_carlo_runs"] = 10
    resp = await client.post(
        "/api/simulation/run",
        json={"assumptions": assumptions, "monte_carlo": True, "sensitivity": True},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["months"]) == 12
    assert body["metrics"]["project_cost"] > 0.0
    assert body["monte_carlo"]["runs"] == 10
    assert len(body["sensitivity"]) == 9


async def test_run_echo_is_the_tidied_payload_and_runs_to_the_same_figures(
    client: httpx.AsyncClient,
) -> None:
    """planning-15: the Simulation page keeps an ad-hoc result current while the
    editor holds either the payload it sent or this echo of it. That is sound
    only because the tidy-up is deterministic and idempotent: posting the echo
    back executes the identical basis and returns the identical figures. These
    are the four tidy-ups the page's test mimic (serverEcho in
    page.result-behaviour.test.tsx) mirrors."""
    headers = await owner_with_farm(client)
    sent = await default_assumptions(client, headers)
    sent["meta"]["horizon_months"] = 24
    sent["meta"]["start_year_month"] = "2026-08"
    # An editor-added event leaves age_months out.
    sent["events"] = [
        {
            "month": 12,
            "kind": "purchase",
            "animal_class": "doe",
            "count": 10,
            "price_per_head": None,
        }
    ]
    sent["sales"]["festival_date_overrides"] = ["2027-05-27"]
    sent["sales"]["monthly_meat_price_multipliers"] = [1.0] * 11 + [1.3]
    sent["sales"]["meat_price_per_kg"] = 370.0
    sent["sales"]["breed_price_premium_pct"] = 0.2

    first = await client.post("/api/simulation/run", json={"assumptions": sent}, headers=headers)
    assert first.status_code == 200, first.text
    echo = json_object(first.json()["executed_assumptions"])
    assert echo["events"] == [
        {
            "month": 12,
            "kind": "purchase",
            "animal_class": "doe",
            "count": 10.0,
            "price_per_head": None,
            "age_months": None,
        }
    ]
    # 2027-05 is simulation month (2027 - 2026) * 12 + 5 - 8 + 1 = 10 for a 2026-08 start.
    assert echo["sales"]["festival_sale_months"] == [10]
    # Eleven 1.0s and a December 1.3 average 12.3 / 12 = 1.025.
    assert echo["sales"]["monthly_meat_price_multipliers"][11] == pytest.approx(1.3 / 1.025)
    assert echo["sales"]["monthly_meat_price_multipliers"][0] == pytest.approx(1.0 / 1.025)
    # 370 * (1 + 0.2) = 444, and the premium is reset so it is never applied twice.
    assert echo["sales"]["meat_price_per_kg"] == pytest.approx(444.0)
    assert echo["sales"]["breed_price_premium_pct"] == 0.0

    second = await client.post("/api/simulation/run", json={"assumptions": echo}, headers=headers)
    assert second.status_code == 200, second.text
    assert second.json()["executed_assumptions"] == echo
    assert second.json()["assumptions_fingerprint"] == first.json()["assumptions_fingerprint"]
    assert second.json()["metrics"] == first.json()["metrics"]
    assert second.json()["months"] == first.json()["months"]


async def test_run_rejects_extra_assumption_field(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["bogus"] = 1  # assumptions schema forbids extra keys
    resp = await client.post(
        "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# RBAC
# ---------------------------------------------------------------------------
async def test_simulation_rbac(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    assumptions = await default_assumptions(client, owner)
    assumptions["meta"]["horizon_months"] = 12

    # A role with no simulation permissions: herd/run/scenario endpoints 403.
    # The /defaults endpoints are global breed reference data (9-9): they only
    # require authentication, not farm permissions.
    no_perms = await worker_headers(client, owner, ["dashboard.view"], "nop@farm.in")
    assert (await client.get("/api/simulation/defaults", headers=no_perms)).status_code == 200
    assert (
        await client.get("/api/simulation/defaults/breeds", headers=no_perms)
    ).status_code == 200
    assert (await client.get("/api/simulation/herd-snapshot", headers=no_perms)).status_code == 403
    run_resp = await client.post(
        "/api/simulation/run", json={"assumptions": assumptions}, headers=no_perms
    )
    assert run_resp.status_code == 403
    assert (await client.get("/api/simulation/scenarios", headers=no_perms)).status_code == 403

    # simulation.view runs and reads but cannot manage scenarios.
    viewer = await worker_headers(client, owner, ["simulation.view"], "view@farm.in")
    assert (await client.get("/api/simulation/defaults", headers=viewer)).status_code == 200
    run_resp = await client.post(
        "/api/simulation/run", json={"assumptions": assumptions}, headers=viewer
    )
    assert run_resp.status_code == 200
    create_resp = await client.post(
        "/api/simulation/scenarios",
        json={"name": "Viewer scenario", "assumptions": assumptions},
        headers=viewer,
    )
    assert create_resp.status_code == 403

    # simulation.manage can create (manage implies the view checks pass too is
    # NOT assumed: manage roles need view for reads, so give both here).
    manager = await worker_headers(
        client, owner, ["simulation.view", "simulation.manage"], "mgr@farm.in"
    )
    create_resp = await client.post(
        "/api/simulation/scenarios",
        json={"name": "Manager scenario", "assumptions": assumptions},
        headers=manager,
    )
    assert create_resp.status_code == 201


# ---------------------------------------------------------------------------
# Scenario CRUD / run / compare
# ---------------------------------------------------------------------------
async def test_scenario_crud(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 12

    created = await create_scenario(client, headers, "Base plan", assumptions)
    assert created["name"] == "Base plan"
    assert created["assumptions"]["meta"]["horizon_months"] == 12
    assert created["created_at"] and created["updated_at"]
    assert created["revision"] == 1

    listing = await client.get("/api/simulation/scenarios", headers=headers)
    assert listing.status_code == 200, listing.text
    assert listing.json() == {
        "items": [created],
        "total": 1,
        "limit": 20,
        "offset": 0,
    }

    fetched = await client.get(f"/api/simulation/scenarios/{created['id']}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == created["id"]

    # Name uniqueness per farm.
    clash = await client.post(
        "/api/simulation/scenarios",
        json={"name": "Base plan", "assumptions": assumptions},
        headers=headers,
    )
    assert clash.status_code == 400

    patched = await client.patch(
        f"/api/simulation/scenarios/{created['id']}",
        json={"name": "Base plan v2", "notes": "updated"},
        headers=headers,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "Base plan v2"
    assert patched.json()["notes"] == "updated"
    assert patched.json()["revision"] == 2

    # Compatibility bridge: a v1 client omitting expected_revision can make
    # this first revision-1 update, but cannot silently overwrite it again.
    legacy_retry = await client.patch(
        f"/api/simulation/scenarios/{created['id']}",
        json={"notes": "stale legacy retry"},
        headers=headers,
    )
    assert legacy_retry.status_code == 409, legacy_retry.text

    # Destructive calls cannot omit their concurrency token.
    missing_delete_revision = await client.delete(
        f"/api/simulation/scenarios/{created['id']}", headers=headers
    )
    assert missing_delete_revision.status_code == 422, missing_delete_revision.text

    # The update above advanced the revision, so a stale delete is rejected
    # instead of silently erasing the newer scenario.
    stale_delete = await client.delete(
        f"/api/simulation/scenarios/{created['id']}",
        params={"expected_revision": created["revision"]},
        headers=headers,
    )
    assert stale_delete.status_code == 409, stale_delete.text

    deleted = await client.delete(
        f"/api/simulation/scenarios/{created['id']}",
        params={"expected_revision": created["revision"] + 1},
        headers=headers,
    )
    assert deleted.status_code == 204
    assert deleted.content == b""
    gone = await client.get(f"/api/simulation/scenarios/{created['id']}", headers=headers)
    assert gone.status_code == 404


async def test_scenario_update_rejects_a_stale_full_assumption_document(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    created = await create_scenario(client, headers, "Versioned plan", assumptions)

    first_document = {**assumptions, "herd": {**assumptions["herd"], "does": 51}}
    first = await client.patch(
        f"/api/simulation/scenarios/{created['id']}",
        json={"expected_revision": created["revision"], "assumptions": first_document},
        headers=headers,
    )
    assert first.status_code == 200, first.text
    assert first.json()["revision"] == created["revision"] + 1

    stale_document = {**assumptions, "herd": {**assumptions["herd"], "bucks": 99}}
    stale = await client.patch(
        f"/api/simulation/scenarios/{created['id']}",
        json={"expected_revision": created["revision"], "assumptions": stale_document},
        headers=headers,
    )
    assert stale.status_code == 409, stale.text
    assert "changed since" in stale.json()["detail"]

    current = await client.get(f"/api/simulation/scenarios/{created['id']}", headers=headers)
    assert current.status_code == 200
    assert current.json()["assumptions"]["herd"]["does"] == 51
    assert current.json()["assumptions"]["herd"]["bucks"] == assumptions["herd"]["bucks"]


async def test_concurrent_scenario_updates_accept_exactly_one_revision(
    client: httpx.AsyncClient,
) -> None:
    """The row lock makes the revision token an atomic compare-and-swap."""
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    created = await create_scenario(client, headers, "Concurrent edit plan", assumptions)
    path = f"/api/simulation/scenarios/{created['id']}"

    first, second = await asyncio.gather(
        client.patch(
            path,
            json={"expected_revision": created["revision"], "notes": "editor one"},
            headers=headers,
        ),
        client.patch(
            path,
            json={"expected_revision": created["revision"], "notes": "editor two"},
            headers=headers,
        ),
    )

    assert sorted([first.status_code, second.status_code]) == [200, 409]
    winner = first if first.status_code == 200 else second
    current = await client.get(path, headers=headers)
    assert current.status_code == 200
    assert current.json()["revision"] == created["revision"] + 1
    assert current.json()["notes"] == winner.json()["notes"]


async def test_scenario_text_rejects_postgres_control_characters(
    client: httpx.AsyncClient,
) -> None:
    """NUL cannot be stored in PostgreSQL text and must be a 422, never a 500."""
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)

    bad_create = await client.post(
        "/api/simulation/scenarios",
        json={"name": "Unsafe\u0000plan", "assumptions": assumptions},
        headers=headers,
    )
    assert bad_create.status_code == 422, bad_create.text

    created = await create_scenario(client, headers, "Safe plan", assumptions)
    bad_update = await client.patch(
        f"/api/simulation/scenarios/{created['id']}",
        json={"notes": "Unsafe\u0000notes"},
        headers=headers,
    )
    assert bad_update.status_code == 422, bad_update.text


async def test_saved_scenario_limit_is_concurrency_safe(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    monkeypatch.setattr(get_settings(), "max_simulation_scenarios_per_farm", 1)

    first, second = await asyncio.gather(
        client.post(
            "/api/simulation/scenarios",
            json={"name": "Capacity A", "assumptions": assumptions},
            headers=headers,
        ),
        client.post(
            "/api/simulation/scenarios",
            json={"name": "Capacity B", "assumptions": assumptions},
            headers=headers,
        ),
    )
    assert sorted([first.status_code, second.status_code]) == [201, 409]
    rejected = first if first.status_code == 409 else second
    assert rejected.json()["detail"] == "This farm has reached its saved-scenario limit."
    listing = await client.get("/api/simulation/scenarios", headers=headers)
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert len(listing.json()["items"]) == 1


async def test_scenario_listing_is_bounded_paginated_and_deterministic(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    created = [
        await create_scenario(client, headers, f"Plan {index:02d}", assumptions)
        for index in range(23)
    ]

    first = await client.get("/api/simulation/scenarios", headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["total"] == 23
    assert first.json()["limit"] == 20
    assert first.json()["offset"] == 0
    assert [item["id"] for item in first.json()["items"]] == [item["id"] for item in created[:20]]
    # Full ScenarioOut rows remain available on every page for load/edit.
    assert first.json()["items"][0]["assumptions"] == assumptions

    second = await client.get(
        "/api/simulation/scenarios",
        params={"limit": 5, "offset": 20},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    assert second.json()["total"] == 23
    assert second.json()["limit"] == 5
    assert second.json()["offset"] == 20
    assert [item["id"] for item in second.json()["items"]] == [item["id"] for item in created[20:]]

    for params in (
        {"limit": 0},
        {"limit": 51},
        {"offset": -1},
        {"offset": MAX_PAGE_OFFSET + 1},
    ):
        rejected = await client.get("/api/simulation/scenarios", params=params, headers=headers)
        assert rejected.status_code == 422, (params, rejected.text)


async def test_scenario_cross_farm_404(client: httpx.AsyncClient) -> None:
    owner_a = await owner_with_farm(client, email="a@farm.in", farm_name="Farm A")
    owner_b = await owner_with_farm(client, email="b@farm.in", farm_name="Farm B")
    assumptions = await default_assumptions(client, owner_a)
    created = await create_scenario(client, owner_a, "A plan", assumptions)

    # Farm B cannot see, run, patch or delete Farm A's scenario.
    assert (
        await client.get(f"/api/simulation/scenarios/{created['id']}", headers=owner_b)
    ).status_code == 404
    assert (
        await client.post(f"/api/simulation/scenarios/{created['id']}/run", headers=owner_b)
    ).status_code == 404
    assert (
        await client.patch(
            f"/api/simulation/scenarios/{created['id']}",
            json={"notes": "hijack"},
            headers=owner_b,
        )
    ).status_code == 404
    assert (
        await client.delete(
            f"/api/simulation/scenarios/{created['id']}",
            params={"expected_revision": created["revision"]},
            headers=owner_b,
        )
    ).status_code == 404
    # And it does not leak into Farm B's list.
    listing = await client.get("/api/simulation/scenarios", headers=owner_b)
    assert listing.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}


async def test_scenario_run(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 12
    created = await create_scenario(client, headers, "Runnable", assumptions)

    resp = await client.post(f"/api/simulation/scenarios/{created['id']}/run", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["months"]) == 12
    assert body["monte_carlo"] is None

    resp = await client.post(
        f"/api/simulation/scenarios/{created['id']}/run",
        params={"monte_carlo": True},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["monte_carlo"]["runs"] == 500


async def test_scenario_compare(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    # 24 months so meat sales (first at month 11) fall inside the horizon.
    assumptions["meta"]["horizon_months"] = 24
    first = await create_scenario(client, headers, "Plan A", assumptions)
    assumptions["sales"]["meat_price_per_kg"] = 500.0  # above the 400 default
    second = await create_scenario(client, headers, "Plan B", assumptions)

    resp = await client.get(
        "/api/simulation/scenarios/compare",
        params={"ids": f"{first['id']},{second['id']}"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [s["name"] for s in body["scenarios"]] == ["Plan A", "Plan B"]
    assert len(body["results"]) == 2
    assert all(len(r["months"]) == 24 for r in body["results"])
    # Higher meat price -> higher NPV for Plan B.
    assert body["results"][1]["metrics"]["npv"] > body["results"][0]["metrics"]["npv"]


# ---------------------------------------------------------------------------
# Scheduled herd events (assumptions.events)
# ---------------------------------------------------------------------------
def purchase_event(month: int = 14) -> dict[str, object]:
    return {"month": month, "kind": "purchase", "animal_class": "doe", "count": 10}


async def test_scenario_events_roundtrip(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 24
    assumptions["events"] = [purchase_event()]

    created = await create_scenario(client, headers, "Events plan", assumptions)
    assert created["assumptions"]["events"] == [
        purchase_event() | {"price_per_head": None, "age_months": None}
    ]

    fetched = await client.get(f"/api/simulation/scenarios/{created['id']}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["assumptions"]["events"][0]["animal_class"] == "doe"

    resp = await client.post(f"/api/simulation/scenarios/{created['id']}/run", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    month14 = body["months"][13]
    assert month14["purchases_head"] >= 10.0  # plus fractional auto-buck top-ups
    # Doe purchases capitalize on the breeding-stock account (model 3.1.0).
    assert month14["purchase_cost"] == 0.0
    assert month14["breeding_stock_capex"] >= 80000.0
    assert any("Purchased 10 doe(s)" in note for note in month14["events"])
    assert body["months"][12]["events"] == []


async def test_scenario_compare_with_events(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 24
    first = await create_scenario(client, headers, "No events", assumptions)
    assumptions["events"] = [purchase_event()]
    second = await create_scenario(client, headers, "Doe purchase", assumptions)

    resp = await client.get(
        "/api/simulation/scenarios/compare",
        params={"ids": f"{first['id']},{second['id']}"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["scenarios"][1]["assumptions"]["events"][0]["kind"] == "purchase"
    base, with_event = body["results"]
    assert any("Purchased" in note for note in with_event["months"][13]["events"])
    # The mid-run purchase is a cost: the event scenario has a lower NPV.
    assert with_event["metrics"]["npv"] < base["metrics"]["npv"]


async def test_run_rejects_invalid_events(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 24

    invalid_events = [
        purchase_event(month=25),  # beyond the horizon
        purchase_event() | {"count": 0},  # count must be > 0
        purchase_event() | {"animal_class": "camel"},  # unknown class
        purchase_event() | {"bogus": 1},  # extra keys forbidden
    ]
    for events in invalid_events:
        payload = assumptions | {"events": [events]}
        resp = await client.post(
            "/api/simulation/run", json={"assumptions": payload}, headers=headers
        )
        assert resp.status_code == 422, events

    # A valid event inside the horizon still runs.
    resp = await client.post(
        "/api/simulation/run",
        json={"assumptions": assumptions | {"events": [purchase_event(month=24)]}},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text


# ---------------------------------------------------------------------------
# Herd snapshot breed parameter
# ---------------------------------------------------------------------------
async def test_herd_snapshot_breed_param(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "G-13", "F", 400)  # ~13-month-old female

    # Osmanabadi (age at first breeding 12): she counts as a doe.
    resp = await client.get("/api/simulation/herd-snapshot", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["does"] == 1
    assert resp.json()["f_growers"] == 0

    # Jamunapari (age at first breeding 15): still a grower at 13 months.
    resp = await client.get(
        "/api/simulation/herd-snapshot", params={"breed": "jamunapari"}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["does"] == 0
    assert resp.json()["f_growers"] == 1
    assert resp.json()["total_head"] == 1


async def test_herd_snapshot_unknown_breed_400(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    resp = await client.get(
        "/api/simulation/herd-snapshot", params={"breed": "merino"}, headers=headers
    )
    assert resp.status_code == 400


async def test_farm_calibration_returns_exact_herd_and_auditable_evidence(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "D-1", "F", 550)
    await make_animal(client, headers, "D-2", "F", 400)
    await make_animal(client, headers, "B-1", "M", None)
    await make_animal(client, headers, "K-1", "F", 30)
    await make_animal(client, headers, "W-1", "F", 120)
    await make_animal(client, headers, "G-1", "M", 240)

    resp = await client.get(
        "/api/simulation/calibration",
        params={"breed": "osmanabadi", "system": "stall_fed", "lookback_months": 24},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    herd = body["assumptions"]["herd"]
    assert {
        key: herd[key]
        for key in (
            "does",
            "bucks",
            "female_kids",
            "female_weaners",
            "female_growers",
            "male_kids",
            "male_weaners",
            "male_growers",
        )
    } == {
        "does": 2,
        "bucks": 1,
        "female_kids": 1,
        "female_weaners": 1,
        "female_growers": 0,
        "male_kids": 0,
        "male_weaners": 0,
        "male_growers": 1,
    }
    # Current head is an opening balance, not evidence that the farmer intends
    # a permanent two-doe ceiling; preserve the breed preset's expansion plan.
    assert herd["max_breeding_does"] == 50
    evidence = {item["path"]: item for item in body["evidence"]}
    assert evidence["herd.does"]["calibrated_value"] == 2
    assert evidence["herd.does"]["sample_size"] == 6
    assert evidence["herd.does"]["confidence"] == "high"
    assert body["coverage_score"] == pytest.approx(1.0 / 7.0)
    assert body["warnings"]
    SimulationAssumptions.model_validate(body["assumptions"])


async def test_farm_calibration_uses_operational_biology_market_and_cost_records(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    does = [
        await make_historical_animal(
            client,
            headers,
            tag=f"CAL-D-{index}",
            sex="F",
            purchase_price=9_000.0,
            weight_kg=30.0,
        )
        for index in range(5)
    ]
    buck = await make_historical_animal(
        client,
        headers,
        tag="CAL-B-1",
        sex="M",
        purchase_price=12_000.0,
        weight_kg=35.0,
    )
    sale_animals = [
        await make_historical_animal(
            client,
            headers,
            tag=f"CAL-S-{index}",
            sex="M",
            purchase_price=None,
            weight_kg=30.0,
        )
        for index in range(5)
    ]
    for animal in sale_animals:
        response = await client.post(
            f"/api/animals/{animal['id']}/status",
            json={"new_status": "SOLD", "sale_price": 12_000.0},
            headers=headers,
        )
        assert response.status_code == 200, response.text

    async with get_sessionmaker()() as db:
        for index, doe in enumerate(does):
            bred_on = date.today() - timedelta(days=300 - index * 10)
            breeding = BreedingRecord(
                farm_id=farm_id,
                doe_id=doe["id"],
                buck_id=buck["id"],
                breeding_date=bred_on,
                ultrasound_date=bred_on + timedelta(days=35),
                ultrasound_result_date=bred_on + timedelta(days=35),
                ultrasound_done=True,
                pregnant=True,
                expected_kidding_date=bred_on + timedelta(days=150),
                outcome="CONFIRMED_PREGNANT",
            )
            db.add(breeding)
            await db.flush()
            kidding = KiddingRecord(
                farm_id=farm_id,
                doe_id=doe["id"],
                date=bred_on + timedelta(days=150),
                breeding_record_id=breeding.id,
            )
            db.add(kidding)
            await db.flush()
            db.add_all(
                [
                    KidEntry(
                        farm_id=farm_id,
                        kidding_record_id=kidding.id,
                        sex=sex,
                        birth_weight=3.25,
                        status="ALIVE",
                    )
                    for sex in ("F", "M")
                ]
            )
        inventory = FeedInventory(
            farm_id=farm_id,
            ingredient="Calibration green fodder",
            category="ROUGHAGE_WET",
            unit="kg",
            qty_on_hand=100.0,
            last_purchase_price_per_kg=Decimal("3.00"),
        )
        db.add(inventory)
        await db.flush()
        db.add_all(
            [
                Transaction(
                    farm_id=farm_id,
                    date=date.today(),
                    type="EXPENSE",
                    category="FEED",
                    amount=Decimal("300.00"),
                    source_type="FEED_PURCHASE",
                    source_id=999_001,
                    feed_inventory_id=inventory.id,
                    feed_quantity_kg=Decimal("100.000"),
                    feed_unit_price_per_kg=Decimal("3.00"),
                ),
                Transaction(
                    farm_id=farm_id,
                    date=date.today(),
                    type="EXPENSE",
                    category="LABOUR",
                    amount=Decimal("24000.00"),
                ),
            ]
        )
        await db.commit()

    resp = await client.get(
        "/api/simulation/calibration",
        params={"lookback_months": 24},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assumptions = resp.json()["assumptions"]
    assert assumptions["growth"]["adult_weight_doe_kg"] == pytest.approx(30.0)
    assert assumptions["growth"]["birth_weight_kg"] == pytest.approx(3.25)
    assert assumptions["growth"]["weight_by_age_months"][0] == pytest.approx(3.25)
    assert assumptions["reproduction"]["conception_rate"] == pytest.approx(1.0)
    assert assumptions["reproduction"]["litter_size"] == pytest.approx(2.0)
    assert assumptions["reproduction"]["gestation_months"] == 5
    assert assumptions["reproduction"]["sex_ratio_female"] == pytest.approx(0.5)
    assert assumptions["sales"]["meat_price_per_kg"] == pytest.approx(400.0)
    assert assumptions["herd"]["doe_purchase_price"] == pytest.approx(9_000.0)
    assert assumptions["feed"]["purchased_green_price_per_kg"] == pytest.approx(3.0)
    # Recurring costs are averaged over the ledger history that exists, not
    # over the window the caller asked for. This fixture books ₹24,000 of
    # labour against a ledger barely a year old, so dividing by the full
    # 24-month request understated it — the direction that makes an
    # unviable project look financeable (a 6-month-old farm queried with the
    # default lookback reported a quarter of its real labour bill).
    labour_per_month = assumptions["costs"]["labour_per_month"]
    assert 24_000.0 / 24 < labour_per_month <= 24_000.0
    assert any("ledger history" in warning for warning in resp.json()["warnings"])
    evidence_paths = {item["path"] for item in resp.json()["evidence"]}
    assert {
        "reproduction.conception_rate",
        "reproduction.litter_size",
        "growth.birth_weight_kg",
        "sales.meat_price_per_kg",
        "feed.purchased_green_price_per_kg",
        "costs.labour_per_month",
    } <= evidence_paths


async def test_conception_calibration_flattens_only_conception_parity(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    does = [
        await make_historical_animal(
            client, headers, tag=f"CAL-CON-{index}", sex="F", purchase_price=None, weight_kg=30
        )
        for index in range(5)
    ]
    buck = await make_historical_animal(
        client, headers, tag="CAL-CON-B", sex="M", purchase_price=None, weight_kg=35
    )
    async with get_sessionmaker()() as db:
        for index, doe in enumerate(does):
            bred_on = date.today() - timedelta(days=90 + index)
            confirmed = index < 4
            db.add(
                BreedingRecord(
                    farm_id=farm_id,
                    doe_id=doe["id"],
                    buck_id=buck["id"],
                    breeding_date=bred_on,
                    ultrasound_date=bred_on + timedelta(days=35),
                    ultrasound_result_date=bred_on + timedelta(days=35),
                    ultrasound_done=True,
                    pregnant=confirmed,
                    expected_kidding_date=(bred_on + timedelta(days=150) if confirmed else None),
                    outcome="CONFIRMED_PREGNANT" if confirmed else "FAILED",
                )
            )
        await db.commit()

    response = await client.get("/api/simulation/calibration", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    parity = body["assumptions"]["reproduction"]["parity_multipliers"]
    evidence = {item["path"] for item in body["evidence"]}
    assert parity["conception_rate"] == [1.0]
    assert len(parity["litter_size"]) > 1
    assert "reproduction.parity_multipliers.conception_rate" in evidence
    assert "reproduction.parity_multipliers.litter_size" not in evidence


async def test_litter_calibration_flattens_only_litter_parity(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    does = [
        await make_historical_animal(
            client, headers, tag=f"CAL-LIT-{index}", sex="F", purchase_price=None, weight_kg=30
        )
        for index in range(5)
    ]
    buck = await make_historical_animal(
        client, headers, tag="CAL-LIT-B", sex="M", purchase_price=None, weight_kg=35
    )
    async with get_sessionmaker()() as db:
        for index, doe in enumerate(does):
            # The services predate the 12-month evidence window while their
            # kiddings fall inside it. This isolates litter evidence from the
            # conception sample without constructing an impossible pregnancy.
            bred_on = date.today() - timedelta(days=400 + index)
            breeding = BreedingRecord(
                farm_id=farm_id,
                doe_id=doe["id"],
                buck_id=buck["id"],
                breeding_date=bred_on,
                ultrasound_date=bred_on + timedelta(days=35),
                ultrasound_result_date=bred_on + timedelta(days=35),
                ultrasound_done=True,
                pregnant=True,
                expected_kidding_date=bred_on + timedelta(days=150),
                outcome="CONFIRMED_PREGNANT",
            )
            db.add(breeding)
            await db.flush()
            kidding = KiddingRecord(
                farm_id=farm_id,
                doe_id=doe["id"],
                date=bred_on + timedelta(days=150),
                breeding_record_id=breeding.id,
            )
            db.add(kidding)
            await db.flush()
            db.add(
                KidEntry(
                    farm_id=farm_id,
                    kidding_record_id=kidding.id,
                    sex="F" if index % 2 == 0 else "M",
                    status="ALIVE",
                )
            )
        await db.commit()

    response = await client.get(
        "/api/simulation/calibration",
        params={"lookback_months": 12},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    parity = body["assumptions"]["reproduction"]["parity_multipliers"]
    evidence = {item["path"] for item in body["evidence"]}
    assert parity["litter_size"] == [1.0]
    assert len(parity["conception_rate"]) > 1
    assert "reproduction.parity_multipliers.litter_size" in evidence
    assert "reproduction.parity_multipliers.conception_rate" not in evidence


async def test_farm_calibration_known_dob_mortality_exposure_starts_at_purchase(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    purchased_on = date.today() - timedelta(days=60)
    died_on = date.today()
    animals: list[JsonObject] = []
    for index in range(10):
        response = await client.post(
            "/api/animals",
            json={
                "tag_number": f"CAL-EXPOSURE-{index}",
                "sex": "F",
                "source": "PURCHASED",
                "current_bucket": "BREEDING",
                "date_of_birth": (date.today() - timedelta(days=800)).isoformat(),
                "purchase_date": purchased_on.isoformat(),
                "weight_kg": 30.0,
                "weight_date": date.today().isoformat(),
                "historical_import_reason": "Mortality exposure regression fixture",
            },
            headers=headers,
        )
        assert response.status_code == 201, response.text
        animals.append(response.json())

    response = await client.post(
        f"/api/animals/{animals[0]['id']}/status",
        json={"new_status": "DEAD", "date": died_on.isoformat()},
        headers=headers,
    )
    assert response.status_code == 200, response.text

    response = await client.get(
        "/api/simulation/calibration",
        params={"lookback_months": 24},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    reference_date = date.fromisoformat(body["reference_date"])
    animal_months = (
        9 * (reference_date - purchased_on).days + (died_on - purchased_on).days
    ) / 30.44
    expected = 1.0 - math.exp(-(1.0 / (animal_months / 12.0)))
    evidence = {item["path"]: item for item in body["evidence"]}

    assert evidence["mortality.adult"]["sample_size"] == 10
    assert evidence["mortality.adult"]["calibrated_value"] == pytest.approx(expected)
    assert body["assumptions"]["mortality"]["adult"] == pytest.approx(expected)


async def test_farm_calibration_excludes_kid_deaths_after_preweaning_window(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    does = [
        await make_historical_animal(
            client,
            headers,
            tag=f"CAL-KID-MORT-{index}",
            sex="F",
            purchase_price=None,
            weight_kg=30.0,
        )
        for index in range(10)
    ]
    buck = await make_historical_animal(
        client,
        headers,
        tag="CAL-KID-MORT-BUCK",
        sex="M",
        purchase_price=None,
        weight_kg=35.0,
    )
    kidding_on = date.today() - timedelta(days=180)

    async with get_sessionmaker()() as db:
        for index, doe in enumerate(does):
            bred_on = kidding_on - timedelta(days=150)
            breeding = BreedingRecord(
                farm_id=farm_id,
                doe_id=doe["id"],
                buck_id=buck["id"],
                breeding_date=bred_on,
                ultrasound_date=bred_on + timedelta(days=35),
                ultrasound_result_date=bred_on + timedelta(days=35),
                ultrasound_done=True,
                pregnant=True,
                expected_kidding_date=kidding_on,
                outcome="CONFIRMED_PREGNANT",
            )
            db.add(breeding)
            await db.flush()
            kidding = KiddingRecord(
                farm_id=farm_id,
                doe_id=doe["id"],
                date=kidding_on,
                breeding_record_id=breeding.id,
            )
            db.add(kidding)
            await db.flush()
            if index == 0:
                status = "DIED"
                mortality_reported_at = kidding_on + timedelta(days=60)
            elif index == 1:
                status = "DIED"
                mortality_reported_at = kidding_on + timedelta(days=120)
            else:
                status = "ALIVE"
                mortality_reported_at = None
            db.add(
                KidEntry(
                    farm_id=farm_id,
                    kidding_record_id=kidding.id,
                    sex="F" if index % 2 == 0 else "M",
                    birth_weight=3.0,
                    status=status,
                    mortality_reported_at=mortality_reported_at,
                )
            )
        await db.commit()

    response = await client.get(
        "/api/simulation/calibration",
        params={"lookback_months": 24},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    evidence = {item["path"]: item for item in body["evidence"]}
    # Whole-phase semantics: the observed fraction is written directly (the
    # old 1-(1-x)^4 annualization inflated a 10% loss into 34.4%).
    assert evidence["mortality.kid_pre_weaning"]["sample_size"] == 10
    assert evidence["mortality.kid_pre_weaning"]["calibrated_value"] == pytest.approx(1.0 / 10.0)
    assert body["assumptions"]["mortality"]["kid_pre_weaning"] == pytest.approx(1.0 / 10.0)


async def test_farm_calibration_validates_inputs_and_cross_domain_permissions(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    viewer = await worker_headers(client, owner, ["simulation.view"], "cal-view@farm.in")
    assert (await client.get("/api/simulation/calibration", headers=viewer)).status_code == 403

    all_views = await worker_headers(
        client,
        owner,
        [
            "simulation.view",
            "animals.view",
            "breeding.view",
            "kidding.view",
            "feeding.view",
            "finance.view",
        ],
        "cal-all@farm.in",
    )
    assert (await client.get("/api/simulation/calibration", headers=all_views)).status_code == 200
    assert (
        await client.get("/api/simulation/calibration", params={"breed": "merino"}, headers=owner)
    ).status_code == 400
    assert (
        await client.get(
            "/api/simulation/calibration", params={"lookback_months": 5}, headers=owner
        )
    ).status_code == 422


async def test_run_can_return_bounded_optimization(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 12
    assumptions["optimization"]["max_candidates"] = 3
    resp = await client.post(
        "/api/simulation/run",
        json={"assumptions": assumptions, "optimization": True},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # 3.5.0: planning-01 (the Bakrid list follows the start month).
    # 3.6.0: planning-04 (held males age with the festival month before sale).
    # 3.7.0: planning-17 (males past 12 months grow to the buck, never past it).
    # 3.8.0: planning-02 (the Bakrid premium only for animals of Qurbani age).
    assert body["model_version"] == "3.8.0"
    assert len(body["assumptions_fingerprint"]) == 64
    assert body["optimization"]["evaluated_candidates"] <= 3
    assert body["optimization"]["feasible_candidates"] >= 0


async def test_simulation_cpu_phase_releases_database_checkout(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ad-hoc, stored, and compare runs do not pin auth/DB transactions."""
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 12
    scenario = await create_scenario(client, headers, "Pool release plan", assumptions)
    real_offloaded = simulation_api._run_offloaded

    request_factories: tuple[Callable[[], Coroutine[Any, Any, httpx.Response]], ...] = (
        lambda: client.post(
            "/api/simulation/run",
            json={"assumptions": assumptions},
            headers=headers,
        ),
        lambda: client.post(
            f"/api/simulation/scenarios/{scenario['id']}/run",
            headers=headers,
        ),
        lambda: client.get(
            "/api/simulation/scenarios/compare",
            params={"ids": str(scenario["id"])},
            headers=headers,
        ),
    )

    try:
        for request_factory in request_factories:
            started = asyncio.Event()
            release = asyncio.Event()

            async def parked_run(
                assumption_set: SimulationAssumptions,
                monte_carlo: bool,
                sensitivity: bool,
                optimization: bool,
                nouns: object = None,
                *,
                started_signal: asyncio.Event = started,
                release_signal: asyncio.Event = release,
            ) -> SimulationResult:
                started_signal.set()
                await release_signal.wait()
                return await real_offloaded(
                    assumption_set,
                    monte_carlo,
                    sensitivity,
                    optimization,
                    nouns,  # type: ignore[arg-type]
                )

            monkeypatch.setattr(simulation_api, "_run_offloaded", parked_run)
            request = asyncio.create_task(request_factory())
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                assert checked_out_connections(get_engine()) == 0
                readiness = await asyncio.wait_for(client.get("/readyz"), timeout=2)
                assert readiness.status_code == 200
            finally:
                release.set()
            response = await asyncio.wait_for(request, timeout=10)
            assert response.status_code == 200, response.text
    finally:
        _run_budget.clear()


# ---------------------------------------------------------------------------
# Per-farm run limiter (9-3): one in-flight run per farm, 429 while busy
# ---------------------------------------------------------------------------
async def test_run_limiter_429_while_run_in_flight(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 12
    # A stored scenario: since the 2026-10-01 audit (08-H2) compare snapshots
    # and validates the scenarios BEFORE entering the run-limits region (like
    # run_scenario), so a nonexistent id answers 404 even while the farm is
    # busy — the busy 429 needs a fetchable scenario to exercise.
    scenario = await create_scenario(client, headers, "Busy compare plan", assumptions)
    farm_id = int(headers["X-Farm-Id"])
    lock = _farm_run_lock(farm_id)
    await lock.acquire()  # simulate an in-flight run for this farm
    try:
        resp = await client.post(
            "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
        )
        assert resp.status_code == 429, resp.text
        resp = await client.get(
            "/api/simulation/scenarios/compare",
            params={"ids": str(scenario["id"])},
            headers=headers,
        )
        assert resp.status_code == 429, resp.text
    finally:
        lock.release()
    # Once the lock is free, the same payload runs.
    resp = await client.post(
        "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
    )
    assert resp.status_code == 200, resp.text


async def test_busy_fast_path_does_not_leak_keyed_run_locks() -> None:
    """The 429 branch raised *before* the try/finally that drops idle keyed
    locks, so every distinct (farm, user) that arrived while the process-wide
    slots were full left two dict entries behind forever — precisely the
    cardinality growth _release_run_lock was written to prevent. The busy path
    is reached with unseen keys exactly when both global slots are taken."""
    keys = range(900_001, 900_051)

    async def never_runs() -> None:  # pragma: no cover - the 429 fires first
        raise AssertionError("operation must not run while capacity is busy")

    owned_leases = 0
    try:
        # Saturate the configured capacity rather than assuming its size.
        # A smaller positive ceiling must still reach the real busy path.
        try:
            async with asyncio.timeout(5):
                while not _global_run_slots.locked():
                    await _global_run_slots.acquire()
                    owned_leases += 1
        except TimeoutError:
            pytest.fail("Could not occupy the available capacity for the busy-path check")
        for key in keys:
            with pytest.raises(HTTPException) as exc_info:
                await _with_run_limits(key, key, never_runs)
            assert exc_info.value.status_code == 429
            assert _global_run_slots.locked(), "Busy rejection returned capacity owned by the test"
    finally:
        for _ in range(owned_leases):
            try:
                _global_run_slots.release()
            except ValueError:
                # An incorrect rejection may already have released a lease.
                # Preserve the ownership assertion instead of masking it.
                break
    assert not any(key in _farm_run_locks for key in keys)
    assert not any(key in _user_run_locks for key in keys)


async def test_cancelled_run_retains_capacity_until_native_worker_finishes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Raw asyncio cancellation abandons AnyIO's await, not its OS thread.

    Releasing the keyed/global guards at that point lets cancel/retry stack
    untracked pure-Python simulations beyond the advertised process ceiling.
    The request unwinds promptly, while native completion retains and later
    releases the admission lease independently.
    """
    farm_id = 910_001
    user_id = 920_001
    started = threading.Event()
    release = threading.Event()

    def parked_run(*_args: object) -> object:
        started.set()
        assert release.wait(timeout=10)
        return object()

    monkeypatch.setattr(simulation_api, "_run", parked_run)
    assumptions = SimulationAssumptions()

    async def operation() -> object:
        return await simulation_api._run_offloaded(
            assumptions,
            False,
            False,
            False,
        )

    request = asyncio.create_task(_with_run_limits(farm_id, user_id, operation))
    try:
        for _ in range(500):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("simulation worker did not start")

        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        farm_lock = _farm_run_locks.get(farm_id)
        user_lock = _user_run_locks.get(user_id)
        assert farm_lock is not None and farm_lock.locked(), (
            "Cancelled native work must retain its farm admission lease"
        )
        assert user_lock is not None and user_lock.locked(), (
            "Cancelled native work must retain its user admission lease"
        )
        assert _global_run_slots._value == 1

        async def must_not_run() -> None:  # pragma: no cover - busy guard fires
            raise AssertionError("same principal ran while canceled native work was live")

        with pytest.raises(HTTPException) as exc_info:
            await _with_run_limits(farm_id, user_id, must_not_run)
        assert exc_info.value.status_code == 429
    finally:
        release.set()

    # Completion releases and retires both keyed guards; cancellation must not
    # leave a permanent busy entry after the native worker really stops.
    for _ in range(500):
        if farm_id not in _farm_run_locks and user_id not in _user_run_locks:
            break
        await asyncio.sleep(0.01)
    else:
        raise AssertionError("native completion did not release simulation capacity")
    assert _global_run_slots._value == 2


async def test_cancelled_queued_run_releases_lease_and_never_starts_late(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancellation may win before AnyIO assigns a worker-thread token."""
    farm_id = 910_002
    user_id = 920_002
    queued = asyncio.Event()
    never_started = asyncio.Event()
    captured: list[tuple[object, tuple[object, ...]]] = []
    engine_calls = 0

    async def parked_thread_submission(function, *args):  # type: ignore[no-untyped-def]
        captured.append((function, args))
        queued.set()
        await never_started.wait()
        return function(*args)

    def counted_run(*_args: object) -> object:
        nonlocal engine_calls
        engine_calls += 1
        return object()

    monkeypatch.setattr(run_limits, "run_in_threadpool", parked_thread_submission)
    monkeypatch.setattr(simulation_api, "_run", counted_run)
    assumptions = SimulationAssumptions()

    async def operation() -> object:
        return await simulation_api._run_offloaded(assumptions, False, False, False)

    request = asyncio.create_task(_with_run_limits(farm_id, user_id, operation))
    await asyncio.wait_for(queued.wait(), timeout=2)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request

    # The queued job did no native work, so cancellation itself returns every
    # capacity lease instead of waiting forever for a wrapper that may never run.
    assert farm_id not in _farm_run_locks
    assert user_id not in _user_run_locks
    assert _global_run_slots._value == 2

    # Model a thread-limiter callback that was already queued and runs late.
    # Its abandoned-state check must skip _run after the lease is gone.
    assert len(captured) == 1
    function, args = captured[0]
    await asyncio.to_thread(function, *args)  # type: ignore[arg-type]
    assert engine_calls == 0


# ---------------------------------------------------------------------------
# Per-user/per-farm CPU budget: concurrency caps bound parallelism, not rate
# ---------------------------------------------------------------------------
def test_run_cost_prices_horizon_and_monte_carlo() -> None:
    """A request's price must track the CPU it will actually burn, otherwise a
    per-request counter lets the schema-maximal body (240 months x 2,000 Monte
    Carlo runs, ~20 s of pure-Python CPU) cost the same as a 12-month run."""
    a = SimulationAssumptions()  # 120 months, 500 Monte Carlo runs
    base_passes = 1 + _BREAK_EVEN_PASSES
    assert _run_cost(a, False, False) == base_passes * 120
    assert _run_cost(a, True, False) == (base_passes + 500) * 120
    assert _run_cost(a, False, True) == (base_passes + _SENSITIVITY_PASSES) * 120
    assert _run_cost(a, False, False, True) == (base_passes + a.optimization.max_candidates) * 120
    a.meta.horizon_months = 240
    a.risk.monte_carlo_runs = 2000
    # The worst case the schema allows must not fit in the window twice.
    assert _run_cost(a, True, True, True) > _RUN_BUDGET_UNITS / 2
    assert _run_cost(a, True, True, True) <= _RUN_BUDGET_UNITS


def test_run_cost_window_expires_and_keeps_scopes_apart() -> None:
    now = [1000.0]
    window = _RunCostWindow(window_seconds=60, budget=100, max_keys=10, clock=lambda: now[0])
    assert not window.is_over_budget("user", 1)
    window.charge("user", 1, 60)
    assert not window.is_over_budget("user", 1)
    window.charge("user", 1, 40)
    assert window.is_over_budget("user", 1)
    assert not window.is_over_budget("farm", 1)  # scopes are independent
    assert not window.is_over_budget("user", 2)  # so are principals
    now[0] += 61.0  # the window slides
    assert not window.is_over_budget("user", 1)


def test_run_cost_window_checks_the_prospective_request_cost() -> None:
    window = _RunCostWindow(window_seconds=60, budget=100, max_keys=10)
    window.charge("user", 1, 99)
    assert not window.would_exceed_budget("user", 1, 1)
    assert window.would_exceed_budget("user", 1, 2)
    assert window.would_exceed_any((("user", 2, 60), ("user", 2, 41)))


def test_run_cost_window_saturation_admits_new_pair_and_preserves_hot_principal() -> None:
    window = _RunCostWindow(window_seconds=60, budget=100, max_keys=4)
    window.charge("user", 99, 99)  # one high-cost run => protected
    window.charge("user", 98, 1)
    window.charge("user", 98, 1)  # repeated cheap runs => protected
    window.charge("farm", 900, 1)
    window.charge("farm", 901, 1)

    new_pair = (("user", 1, 1), ("farm", 1, 1))
    assert not window.would_exceed_any(new_pair)
    window.charge_many(new_pair)

    assert len(window._spend) == 4
    assert set(window._spend) == {
        ("user", 99),
        ("user", 98),
        ("user", 1),
        ("farm", 1),
    }
    assert set(window._totals) == set(window._spend)
    assert set(window._cold).isdisjoint(window._protected)
    assert set(window._cold) | set(window._protected) == set(window._spend)
    assert window.would_exceed_budget("user", 99, 2)


def test_run_cost_window_all_protected_saturation_evicts_oldest_deterministically() -> None:
    window = _RunCostWindow(window_seconds=60, budget=100, max_keys=2)
    for principal in (1, 2):
        window.charge("user", principal, 50)
        window.charge("user", principal, 50)

    window.charge("user", 3, 1)

    assert set(window._spend) == {("user", 2), ("user", 3)}
    assert window.is_over_budget("user", 2)


def test_run_cost_window_probe_refreshes_cold_lru_recency() -> None:
    window = _RunCostWindow(window_seconds=60, budget=100, max_keys=2)
    window.charge("user", 1, 1)
    window.charge("user", 2, 1)
    assert not window.would_exceed_budget("user", 1, 1)  # user 1 is now newest

    window.charge("user", 3, 1)

    assert set(window._spend) == {("user", 1), ("user", 3)}


def test_run_cost_window_lazily_expires_saturated_candidates() -> None:
    now = [1000.0]
    window = _RunCostWindow(
        window_seconds=60,
        budget=100,
        max_keys=2,
        clock=lambda: now[0],
    )
    window.charge("user", 1, 50)
    window.charge("user", 1, 50)
    window.charge("farm", 1, 1)
    now[0] += 61.0

    window.charge("user", 2, 1)

    assert ("user", 2) in window._spend
    assert not window.is_over_budget("user", 1)
    assert set(window._spend) == {("user", 2)}


def test_saturated_run_cost_admission_does_constant_bucket_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Operation-count benchmark: saturation work is independent of map size."""
    window = _RunCostWindow(window_seconds=60, budget=100, max_keys=10_000)
    for principal in range(10_000):
        window.charge("user", principal, 1)

    class NonIterableLedger(dict[tuple[str, int], object]):
        def __iter__(self) -> Never:
            raise AssertionError("saturated admission must not scan the principal ledger")

        def keys(self) -> Never:
            raise AssertionError("saturated admission must not scan the principal ledger")

    # Membership/get/set/pop remain available, but any accidental whole-map
    # set/dict-view operation fails deterministically instead of relying on a
    # timing threshold in CI.
    window._spend = NonIterableLedger(window._spend)  # type: ignore[assignment]

    prune_calls = 0
    original = window._prune_bucket

    def counted(bucket: tuple[str, int], *, touch: bool) -> int:
        nonlocal prune_calls
        prune_calls += 1
        return original(bucket, touch=touch)

    monkeypatch.setattr(window, "_prune_bucket", counted)
    window.charge_many((("user", 20_001, 1), ("farm", 20_001, 1)))

    assert len(window._spend) == 10_000
    assert len(window._totals) == 10_000
    assert len(window._cold) + len(window._protected) == 10_000
    assert prune_calls == 4  # two requested keys + two LRU eviction candidates


async def test_run_endpoint_key_saturation_does_not_globally_reject_new_farm(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 12
    _run_budget.clear()
    monkeypatch.setattr(_run_budget, "_max_keys", 2)
    _run_budget.charge("user", 999_999_991, 1)
    _run_budget.charge("farm", 999_999_991, 1)
    try:
        response = await client.post(
            "/api/simulation/run",
            json={"assumptions": assumptions},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        tracked = set(_run_budget._spend)
        assert len(tracked) == 2
        assert ("farm", int(headers["X-Farm-Id"])) in tracked
        assert sum(scope == "user" for scope, _key in tracked) == 1
        assert ("user", 999_999_991) not in tracked
        assert ("farm", 999_999_991) not in tracked
    finally:
        _run_budget.clear()


async def test_run_endpoint_rejects_a_request_that_would_cross_cpu_budget(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 12
    farm_id = int(headers["X-Farm-Id"])
    cost = _run_cost(SimulationAssumptions.model_validate(assumptions), False, False)
    _run_budget.charge("farm", farm_id, _RUN_BUDGET_UNITS - cost + 1)
    try:
        response = await client.post(
            "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
        )
        assert response.status_code == 429, response.text
        assert "budget" in response.json()["detail"]
    finally:
        _run_budget.clear()


async def test_run_endpoints_429_once_the_cpu_budget_is_spent(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 12
    farm_id = int(headers["X-Farm-Id"])
    created = await create_scenario(client, headers, "Budgeted", assumptions)
    try:
        resp = await client.post(
            "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
        )
        assert resp.status_code == 200, resp.text

        _run_budget.charge("farm", farm_id, _RUN_BUDGET_UNITS)
        for resp in (
            await client.post(
                "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
            ),
            await client.post(f"/api/simulation/scenarios/{created['id']}/run", headers=headers),
            await client.get(
                "/api/simulation/scenarios/compare",
                params={"ids": str(created["id"])},
                headers=headers,
            ),
        ):
            assert resp.status_code == 429, resp.text
            assert "budget" in resp.json()["detail"]
            assert resp.headers["Retry-After"]
    finally:
        _run_budget.clear()
    # With the budget released the same payload runs again.
    resp = await client.post(
        "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
    )
    assert resp.status_code == 200, resp.text


async def test_run_limiter_is_per_farm(client: httpx.AsyncClient) -> None:
    owner_a = await owner_with_farm(client, email="a@farm.in", farm_name="Farm A")
    owner_b = await owner_with_farm(client, email="b@farm.in", farm_name="Farm B")
    assumptions = await default_assumptions(client, owner_a)
    assumptions["meta"]["horizon_months"] = 12
    lock = _farm_run_lock(int(owner_a["X-Farm-Id"]))
    await lock.acquire()
    try:
        # Farm A is busy; farm B's run is unaffected.
        resp = await client.post(
            "/api/simulation/run", json={"assumptions": assumptions}, headers=owner_b
        )
        assert resp.status_code == 200, resp.text
    finally:
        lock.release()


# ---------------------------------------------------------------------------
# Stale scenario rows (9-6): visible-but-disabled in listings, 422 elsewhere
# ---------------------------------------------------------------------------
async def _corrupt_scenario_row(scenario_id: int) -> None:
    """Simulate a row stored under an older/looser assumptions schema."""
    async with get_sessionmaker()() as db:
        await db.execute(
            text("UPDATE simulation_scenarios SET assumptions = :blob WHERE id = :sid"),
            {"blob": '{"bogus": 1}', "sid": scenario_id},
        )
        await db.commit()


async def test_stale_scenario_row_never_500s(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["meta"]["horizon_months"] = 12
    good = await create_scenario(client, headers, "Good", assumptions)
    stale = await create_scenario(client, headers, "Stale", assumptions)
    await _corrupt_scenario_row(stale["id"])

    # Keep the bad row visible so a farmer can understand and repair/delete it;
    # silently dropping stored work made it look as though data had vanished.
    listing = await client.get("/api/simulation/scenarios", headers=headers)
    assert listing.status_code == 200, listing.text
    page = listing.json()
    assert page["total"] == 2
    assert page["limit"] == 20
    assert page["offset"] == 0
    listed = page["items"]
    assert [s["name"] for s in listed] == ["Good", "Stale"]
    assert listed[0]["valid"] is True
    assert listed[0]["assumptions"] is not None
    assert listed[1]["valid"] is False
    assert listed[1]["assumptions"] is None
    assert "current schema" in listed[1]["validation_error"]

    # Get / run / compare surface a clean 422 for the affected scenario.
    resp = await client.get(f"/api/simulation/scenarios/{stale['id']}", headers=headers)
    assert resp.status_code == 422, resp.text
    resp = await client.post(f"/api/simulation/scenarios/{stale['id']}/run", headers=headers)
    assert resp.status_code == 422, resp.text
    resp = await client.get(
        "/api/simulation/scenarios/compare",
        params={"ids": f"{good['id']},{stale['id']}"},
        headers=headers,
    )
    assert resp.status_code == 422, resp.text

    # Update rescues the row with fresh, valid assumptions; delete works too.
    patched = await client.patch(
        f"/api/simulation/scenarios/{stale['id']}",
        json={"assumptions": assumptions},
        headers=headers,
    )
    assert patched.status_code == 200, patched.text
    deleted = await client.delete(
        f"/api/simulation/scenarios/{stale['id']}",
        params={"expected_revision": patched.json()["revision"]},
        headers=headers,
    )
    assert deleted.status_code == 204


# ---------------------------------------------------------------------------
# N6: sensitivity mutator must not crash on schema-valid inputs.
# ---------------------------------------------------------------------------
async def test_sensitivity_clamps_kid_pre_weaning_at_ceiling(client: httpx.AsyncClient) -> None:
    """Base kid_pre_weaning=0.9 (schema max). Sensitivity used to multiply by
    1.2 → 1.08 → monthly_mortality_rate(-0.08) → math.pow(negative, 1/12) →
    ValueError → 500. Clamped at 0.9 in the mutator; run must return 200."""
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["mortality"]["kid_pre_weaning"] = 0.9
    assumptions["meta"]["horizon_months"] = 12
    resp = await client.post(
        "/api/simulation/run",
        json={"assumptions": assumptions, "sensitivity": True},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    # Sensitivity output must still contain the kid_pre_weaning entry
    # (clamped, not skipped).
    assert any(
        item["parameter"] == "kid_pre_weaning_mortality" for item in resp.json()["sensitivity"]
    )


async def test_sensitivity_clamps_litter_size_at_ceiling(client: httpx.AsyncClient) -> None:
    """Base litter_size=4.0 (schema max). Sensitivity used to multiply by
    1.2 → 4.8 (exceeded the biological ceiling). Clamped at 4.0."""
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["reproduction"]["litter_size"] = 4.0
    assumptions["meta"]["horizon_months"] = 12
    resp = await client.post(
        "/api/simulation/run",
        json={"assumptions": assumptions, "sensitivity": True},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text


async def test_adult_weight_below_yearling_curve_is_422(client: httpx.AsyncClient) -> None:
    """adult_weight_doe_kg < max(weight_by_age_months[:13]) would yield a
    monotonically DECREASING weight curve past age 12 — MED."""
    headers = await owner_with_farm(client)
    assumptions = await default_assumptions(client, headers)
    assumptions["growth"]["adult_weight_doe_kg"] = 1.0  # far below the yearling weight
    resp = await client.post(
        "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
    )
    assert resp.status_code == 422, resp.text


def test_run_validated_maps_value_errors_to_a_clean_422() -> None:
    """P1-5's escape path (2026-09-20 audit): sensitivity and optimization
    mutate a valid scenario and re-validate every variant, so a ValueError
    escaping the analysis (pydantic's ValidationError subclasses it) is an
    INPUT problem and must leave the API as a 422 — never an unhandled 500.
    Driven deterministically with an incoherent document that only trips the
    engine's re-validation (programmatic mutation bypasses field validators):
    0.85 loan + 0.50 subsidy > 1."""
    bad = SimulationAssumptions()
    bad.finance.subsidy_fraction = 0.5
    with pytest.raises(HTTPException) as exc_info:
        simulation_api._run_validated(bad, monte_carlo=False, sensitivity=True, optimization=True)
    assert exc_info.value.status_code == 422
    assert "not simulable" in exc_info.value.detail


def test_run_validated_completes_the_sale_age_boundary_analysis() -> None:
    """The same analysis pair over the P1-5 boundary scenario itself — a
    male-grower purchase arriving at 8 months with sale_age_months=9 — must
    complete through the API's validated entry instead of raising."""
    from app.simulation import MetaAssumptions
    from app.simulation.assumptions import GrowthAssumptions, HerdEventAssumptions

    boundary = SimulationAssumptions(
        meta=MetaAssumptions(horizon_months=24),
        growth=GrowthAssumptions(sale_age_months=9),
        events=[
            HerdEventAssumptions(
                month=20, kind="purchase", animal_class="male_grower", count=5, age_months=8
            )
        ],
    )
    result = simulation_api._run_validated(
        boundary, monte_carlo=False, sensitivity=True, optimization=True
    )
    assert result.sensitivity is not None and len(result.sensitivity) == 9
    assert result.optimization is not None and result.optimization.evaluated_candidates >= 1


async def test_farm_calibration_labour_is_a_per_labourer_wage_not_the_farm_total(
    client: httpx.AsyncClient,
) -> None:
    """The engine charges ``labour_units_for(does, ...) *
    costs.labour_per_month`` — attendants in HALF units (ceil(2 x does /
    threshold) / 2) — so calibration must store a per-head-of-staff wage on
    that same basis. Writing the farm's whole monthly bill into the field made
    the engine re-multiply it by the labourer count; and splitting the bill
    across WHOLE attendants halved the modelled bill of every flock the engine
    books at half units (P2-4, 2026-09-20 audit). 30 does at the 60-doe
    threshold imply HALF an attendant on the engine's basis while
    whole-attendant math would say 1.0 — exactly the count where the two bases
    diverge (the old 160-doe fixture passed coincidentally: 3.0 both ways)."""
    from app.simulation.engine import labour_units_for

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])

    # Fewer does than the per-labourer threshold: a fractional attendant.
    head_count = 30
    async with get_sessionmaker()() as db:
        db.add_all(
            [
                Animal(
                    farm_id=farm_id,
                    tag_number=f"LAB-{index:04d}",
                    sex="F",
                    status="ACTIVE",
                    source="PURCHASED",
                    current_bucket="BREEDING",
                    date_of_birth=date.today() - timedelta(days=800),
                    purchase_date=date.today() - timedelta(days=400),
                )
                for index in range(head_count)
            ]
        )
        db.add(
            Transaction(
                farm_id=farm_id,
                date=date.today(),
                type="EXPENSE",
                category="LABOUR",
                amount=Decimal("90000.00"),
            )
        )
        await db.commit()

    resp = await client.get(
        "/api/simulation/calibration", params={"lookback_months": 6}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assumptions = body["assumptions"]

    threshold = assumptions["costs"]["labour_per_head_threshold"]
    labour_units = labour_units_for(head_count, family_labour=False, heads_per_worker=threshold)
    # The engine's half-attendant basis: max(0.5, ceil(2 x does / threshold) / 2).
    assert labour_units == 0.5, "fixture must imply a FRACTIONAL attendant to discriminate"
    # ...and it must genuinely differ from the whole-attendant basis the test
    # used to assert (max(1, ceil(does / threshold)) == 1.0 here).
    assert labour_units != max(1, math.ceil(head_count / threshold))

    per_labourer = assumptions["costs"]["labour_per_month"]
    # The round trip the engine performs must reproduce the farm's real bill:
    # 0.5 attendant x 180,000 == the 90,000 actually spent this month.
    assert per_labourer == pytest.approx(90_000.0 / labour_units)
    assert per_labourer * labour_units == pytest.approx(90_000.0)

    evidence = {item["path"]: item for item in body["evidence"]}
    assert "0.5 attendant unit" in evidence["costs.labour_per_month"]["method"]
    assert "attendant unit" in evidence["costs.labour_per_month"]["method"]


async def test_farm_calibration_labour_with_zero_attendant_units_preserves_the_wage(
    client: httpx.AsyncClient,
) -> None:
    """P2-4's zero-unit evidence path: with no adult females (or family labour)
    the engine books ZERO paid attendants, so no per-attendant wage can be
    inferred from the farm's bill. The configured wage must survive with an
    explicit note — not be zeroed, and not divided by zero."""
    from app.simulation.engine import labour_units_for

    # The engine's basis itself: family labour and an empty flock book 0.0.
    assert labour_units_for(30, family_labour=True, heads_per_worker=60) == 0.0
    assert labour_units_for(0, family_labour=False, heads_per_worker=60) == 0.0

    headers = await owner_with_farm(client, email="zero-attendant@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        # A buck-only farm: counts["does"] == 0 -> zero implied attendants.
        db.add(
            Animal(
                farm_id=farm_id,
                tag_number="B-ONLY",
                sex="M",
                status="ACTIVE",
                source="PURCHASED",
                current_bucket="BREEDING",
                date_of_birth=date.today() - timedelta(days=800),
                purchase_date=date.today() - timedelta(days=400),
            )
        )
        db.add(
            Transaction(
                farm_id=farm_id,
                date=date.today(),
                type="EXPENSE",
                category="LABOUR",
                amount=Decimal("90000.00"),
            )
        )
        await db.commit()

    resp = await client.get(
        "/api/simulation/calibration", params={"lookback_months": 6}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # The configured wage is preserved (the preset default), not zeroed.
    assert body["assumptions"]["costs"]["labour_per_month"] == pytest.approx(14_000.0)
    evidence = {item["path"]: item for item in body["evidence"]}
    method = evidence["costs.labour_per_month"]["method"]
    assert "NOT spread onto a per-attendant wage" in method
    assert "implies 0 paid attendant units" in method


async def test_daily_ops_defends_against_declared_nonfinite_worker_output(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Defensive worker-output fault contract, not public-input reachability.

    An untouched real daily engine first serves the valid public request200.
    The next real result is copied with one declared output float set to+Inf.
    Native completion is drained before patch/client teardown and the422 oracle;
    otherwise-unbounded native cleanup relies on the external phase budget.
    """
    import json
    from typing import cast

    from app.api import ops_simulation as daily_ops_api
    from app.simulation.daily_ops import DailyOpsInput, DailyOpsResult
    from app.simulation.daily_ops import run_daily_ops as actual_daily_run

    transport = client._transport
    if not isinstance(transport, httpx.ASGITransport):
        raise RuntimeError("The owned browser requires the actual fixture ASGI app")

    api_symbols = vars(daily_ops_api)
    real_run = actual_daily_run
    real_offload = run_limits._offload
    real_finite_payload = run_limits._finite_payload
    if (
        api_symbols["run_daily_ops"] is not real_run
        or api_symbols["_offload"] is not real_offload
        or api_symbols["_finite_payload"] is not real_finite_payload
    ):
        raise RuntimeError("The actual API must retain its real typed engine/helper bindings")
    requests: list[asyncio.Task[httpx.Response]] = []
    native_completions: list[asyncio.Future[None]] = []
    offload_calls = 0
    wrapped_calls = 0
    injections = 0
    original_dump_finite = False
    copied_dump_nonfinite = False
    normal_succeeded = False
    normal_status: int | None = None
    fault_response: httpx.Response | None = None
    document: dict[str, object] = {
        "start_date": "2026-01-01",
        "horizon_days": 7,
        "seed": 2026,
        "animals": [{"tag": "B1", "sex": "F", "bucket": "BREEDING", "age_months": 18}],
        "params": {"conception_rate": 0.0, "adult_annual_mortality": 0.0},
        "include_ledger": False,
    }

    async def observe_offload[ResultT](work: Callable[[], ResultT]) -> ResultT:
        nonlocal offload_calls
        completions = run_limits._native_run_completions.get()
        if completions is None:
            raise RuntimeError("Real run admission did not install its completion tracker")
        before = len(completions)
        offload_calls += 1
        try:
            return cast("ResultT", await real_offload(work))
        finally:
            added = completions[before:]
            for completion in added:
                if completion not in native_completions:
                    native_completions.append(completion)
            if len(added) != 1:
                raise RuntimeError("The real offload must register one native completion")

    def inject_one_output_float(
        payload: DailyOpsInput, *, max_result_head_days: int | None = None
    ) -> DailyOpsResult:
        nonlocal wrapped_calls, injections, original_dump_finite, copied_dump_nonfinite
        wrapped_calls += 1
        if wrapped_calls != 1:
            raise RuntimeError("The declared output fault must wrap one real engine call")
        result = real_run(payload, max_result_head_days=max_result_head_days)
        if not isinstance(result, DailyOpsResult) or not result.days or not result.days[0].feeding:
            raise RuntimeError("The real daily result did not provide the declared feed leaf")
        original_dump = result.model_dump()
        original_dump_finite = real_finite_payload(original_dump)
        if not original_dump_finite:
            raise RuntimeError("The real engine result was nonfinite before fault injection")
        day = result.days[0]
        line = day.feeding[0]
        original_value = line.morning_kg
        if not isinstance(original_value, float) or not math.isfinite(original_value):
            raise RuntimeError("The declared real feed leaf must initially be a finite float")
        feeding = list(day.feeding)
        feeding[0] = line.model_copy(update={"morning_kg": math.inf})
        days = list(result.days)
        days[0] = day.model_copy(update={"feeding": feeding})
        changed = result.model_copy(update={"days": days})
        diagnostic_dump = changed.model_dump()
        copied_dump_nonfinite = not real_finite_payload(diagnostic_dump)
        injected_value = diagnostic_dump["days"][0]["feeding"][0]["morning_kg"]
        if (
            not isinstance(injected_value, float)
            or not math.isinf(injected_value)
            or injected_value <= 0
            or not copied_dump_nonfinite
        ):
            raise RuntimeError(
                "The copied result did not contain the one declared positive infinity"
            )
        # Only this diagnostic dump is restored for comparison; the real model
        # stays untouched and the returned copied model retains its declared fault.
        diagnostic_dump["days"][0]["feeding"][0]["morning_kg"] = original_value
        if diagnostic_dump != original_dump or result.model_dump() != original_dump:
            raise RuntimeError("The output fault changed more than its declared real leaf")
        injections += 1
        return changed

    async def finish_owned() -> None:
        request_outcomes = await asyncio.gather(*requests, return_exceptions=True)
        # Every observer finally has now registered its real native completion.
        completions = tuple(native_completions)
        native_outcomes = await asyncio.gather(*completions, return_exceptions=True)
        for outcome in [*request_outcomes, *native_outcomes]:
            if isinstance(outcome, BaseException):
                raise RuntimeError("An owned request or real native completion failed") from outcome
        if any(not completion.done() or completion.cancelled() for completion in completions):
            raise RuntimeError("Real native completion was not successfully drained")

    async def drain_owned() -> None:
        cleanup = asyncio.create_task(finish_owned())
        interrupted: asyncio.CancelledError | None = None
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError as error:
                if cleanup.cancelled():
                    raise RuntimeError("The owned drain task itself was cancelled") from error
                interrupted = error
        cleanup.result()
        if interrupted is not None:
            raise interrupted

    with monkeypatch.context() as patches:
        patches.setattr(daily_ops_api, "_offload", observe_offload)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=transport.app, raise_app_exceptions=True),
            base_url=client.base_url,
            event_hooks={"request": list(client.event_hooks["request"])},
        ) as browser:
            primary_error: BaseException | None = None
            try:
                try:
                    headers = await owner_with_farm(
                        browser, email="declared-output-fault@ops-sim.in"
                    )
                except AssertionError as error:
                    raise RuntimeError("Genuine public owner/farm setup failed") from error

                async def public_run() -> httpx.Response:
                    request = asyncio.create_task(
                        browser.post("/api/ops-sim/run", json=document, headers=headers)
                    )
                    requests.append(request)
                    return await asyncio.shield(request)

                if api_symbols["run_daily_ops"] is not real_run:
                    raise RuntimeError("The normal public premise must use the untouched engine")
                normal = await public_run()
                normal_status = normal.status_code
                if normal.status_code != 200:
                    raise RuntimeError(
                        "The untouched real daily engine did not serve the200 premise"
                    )
                normal_succeeded = True
                patches.setattr(daily_ops_api, "run_daily_ops", inject_one_output_float)
                fault_response = await public_run()
            except BaseException as error:
                primary_error = error
                raise
            finally:
                try:
                    await drain_owned()
                except BaseException as cleanup_error:
                    if primary_error is not None:
                        raise BaseExceptionGroup(
                            "Owned request and cleanup errors", [primary_error, cleanup_error]
                        ) from None
                    raise

    if (
        not normal_succeeded
        or normal_status != 200
        or not original_dump_finite
        or not copied_dump_nonfinite
        or wrapped_calls != 1
        or injections != 1
        or offload_calls != 2
        or len(native_completions) != 2
        or fault_response is None
    ):
        raise RuntimeError("The complete normal-and-declared-fault workflow was not observed")
    if api_symbols["run_daily_ops"] is not real_run or api_symbols["_offload"] is not real_offload:
        raise RuntimeError("The observed real API functions were not restored")
    body = fault_response.json()
    if (
        not isinstance(body, dict)
        or body.get("detail") != "These inputs produce non-finite results."
    ):
        raise RuntimeError("The actual response did not come from the nonfinite output policy")
    observations = {
        "contract": "declared_worker_output_fault",
        "natural_input_reachability": False,
        "normal_status": normal_status,
        "fault_status": fault_response.status_code,
        "second_real_engine_dump_finite": original_dump_finite,
        "copied_real_model_dump_nonfinite": copied_dump_nonfinite,
        "injected_leaf": "days[0].feeding[0].morning_kg",
        "wrapped_real_engine_calls": wrapped_calls,
        "injections": injections,
        "offload_calls": offload_calls,
        "real_native_completions": len(native_completions),
        "real_native_completions_successful": all(
            completion.done() and not completion.cancelled() for completion in native_completions
        ),
        "nonfinite_policy_detail_seen": body.get("detail")
        == "These inputs produce non-finite results.",
    }
    with capsys.disabled():
        print("OPS_DECLARED_WORKER_OUTPUT " + json.dumps(observations, sort_keys=True), flush=True)
    assert fault_response.status_code == 422


async def test_distinct_public_principals_share_native_simulation_capacity(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Two independent public jobs share native admission until real completion.

    A transparent wrapper retains the first real result in its actual native
    worker before production signals completion. It controls completion order,
    preserves the real work/result, and never edits a semaphore or admission lease.
    The gate has a local deadline; final native drain relies on the external phase
    budget if real engine work itself does not finish.
    """
    import json
    from typing import cast

    transport = client._transport
    if not isinstance(transport, httpx.ASGITransport):
        raise RuntimeError("The owned browser requires the actual fixture ASGI app")
    symbols = vars(simulation_api)
    original_symbols = {
        name: symbols[name]
        for name in ("_run", "_run_validated", "_run_offloaded", "_run_for_farm", "_offload")
    }
    real_offload = run_limits._offload
    real_finite_payload = run_limits._finite_payload
    if original_symbols["_offload"] is not real_offload:
        raise RuntimeError("The public simulation API must use its real production offload")

    loop = asyncio.get_running_loop()
    first_result_ready = asyncio.Event()
    release_first = threading.Event()
    state_lock = threading.Lock()
    requests: list[asyncio.Task[httpx.Response]] = []
    tracker_records: list[tuple[list[asyncio.Future[None]], int]] = []
    native_completions: list[asyncio.Future[None]] = []
    engine_results: dict[int, SimulationResult] = {}
    offload_calls = 0
    first_pending_before_second = False
    first_pending_after_second = False
    first_completion: asyncio.Future[None] | None = None
    second_response: httpx.Response | None = None
    first_request: asyncio.Task[httpx.Response] | None = None
    owners: list[dict[str, str]] = []
    farm_ids: list[int] = []
    user_ids: list[int] = []
    documents: list[dict[str, object]] = []

    async def observe_offload[ResultT](work: Callable[[], ResultT]) -> ResultT:
        nonlocal offload_calls
        tracker = run_limits._native_run_completions.get()
        if tracker is None:
            raise RuntimeError("Real admission did not install its native completion tracker")
        before = len(tracker)
        tracker_records.append((tracker, before))
        offload_calls += 1
        job = offload_calls

        def observed_work() -> ResultT:
            result = work()
            if not isinstance(result, SimulationResult):
                raise RuntimeError("The unchanged real engine did not return SimulationResult")
            if not real_finite_payload(result.model_dump()):
                raise RuntimeError("The real engine result was not finite")
            with state_lock:
                if job in engine_results:
                    raise RuntimeError("A real engine job was observed more than once")
                engine_results[job] = result
            if job == 1:
                loop.call_soon_threadsafe(first_result_ready.set)
                if not release_first.wait(timeout=30):
                    raise RuntimeError("The owned native completion gate was not released")
            return cast("ResultT", result)

        # Production creates and resolves its own actual completion Future.
        # The original callback is executed exactly once, with its result unchanged.
        return cast("ResultT", await real_offload(observed_work))

    async def finish_owned() -> None:
        request_outcomes = await asyncio.gather(*requests, return_exceptions=True)
        invariant_errors: list[BaseException] = []
        for tracker, before in tracker_records:
            added = tracker[before:]
            if len(added) != 1:
                invariant_errors.append(
                    RuntimeError("Each real offload must register one production completion")
                )
            for completion in added:
                if not isinstance(completion, asyncio.Future):
                    invariant_errors.append(
                        RuntimeError("A production tracker value was not a Future")
                    )
                    continue
                if all(completion is not previous for previous in native_completions):
                    native_completions.append(completion)
        native_outcomes = await asyncio.gather(*native_completions, return_exceptions=True)
        errors = invariant_errors + [
            outcome
            for outcome in [*request_outcomes, *native_outcomes]
            if isinstance(outcome, BaseException)
        ]
        if errors:
            raise BaseExceptionGroup("Owned HTTP or real native completion failed", errors)
        if any(not item.done() or item.cancelled() for item in native_completions):
            raise RuntimeError("A production native completion was not successfully drained")

    async def drain_owned() -> None:
        cleanup = asyncio.create_task(finish_owned())
        interrupted: asyncio.CancelledError | None = None
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError as error:
                if cleanup.cancelled():
                    raise RuntimeError("The owned drain itself was cancelled") from error
                interrupted = error
        cleanup.result()
        if interrupted is not None:
            raise interrupted

    with monkeypatch.context() as patches:
        patches.setattr(simulation_api, "_offload", observe_offload)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=transport.app, raise_app_exceptions=True),
            base_url=client.base_url,
            event_hooks={"request": list(client.event_hooks["request"])},
        ) as browser:
            primary_error: BaseException | None = None
            try:
                for suffix in ("a", "b"):
                    try:
                        owner = await owner_with_farm(
                            browser,
                            email=f"native-capacity-{suffix}@public-sim.in",
                            farm_name=f"Native capacity {suffix}",
                        )
                        assumptions = await default_assumptions(browser, owner)
                    except AssertionError as error:
                        raise RuntimeError("Genuine public owner/default setup failed") from error
                    me = await browser.get("/api/auth/me", headers=owner)
                    if me.status_code != 200:
                        raise RuntimeError("The real public owner identity was not readable")
                    identity = me.json()
                    if not isinstance(identity, dict):
                        raise RuntimeError("The real owner identity was not an object")
                    user_id = identity.get("id")
                    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
                        raise RuntimeError("The real public owner identity lacked a valid id")
                    farm_id = int(owner["X-Farm-Id"])
                    if farm_id <= 0:
                        raise RuntimeError("The real public farm identity was not positive")
                    meta = assumptions.get("meta")
                    if not isinstance(meta, dict):
                        raise RuntimeError("The actual default assumptions lacked meta")
                    meta["horizon_months"] = 12
                    owners.append(owner)
                    user_ids.append(user_id)
                    farm_ids.append(farm_id)
                    documents.append({"assumptions": assumptions})
                if len(set(user_ids)) != 2 or len(set(farm_ids)) != 2:
                    raise RuntimeError("The real jobs require distinct users and farms")

                first_request = asyncio.create_task(
                    browser.post("/api/simulation/run", json=documents[0], headers=owners[0])
                )
                requests.append(first_request)
                async with asyncio.timeout(15):
                    await first_result_ready.wait()
                if len(tracker_records) != 1:
                    raise RuntimeError("The first real job did not own its unique tracker")
                tracker, before = tracker_records[0]
                added = tracker[before:]
                if len(added) != 1:
                    raise RuntimeError("The first real job lacked its production completion")
                first_completion = added[0]
                first_pending_before_second = (
                    not first_completion.done()
                    and not first_completion.cancelled()
                    and not first_request.done()
                    and not release_first.is_set()
                )
                if not first_pending_before_second:
                    raise RuntimeError("The real first native job was not pending before B")

                second_request = asyncio.create_task(
                    browser.post("/api/simulation/run", json=documents[1], headers=owners[1])
                )
                requests.append(second_request)
                async with asyncio.timeout(15):
                    second_response = await asyncio.shield(second_request)
                first_pending_after_second = (
                    not first_completion.done()
                    and not first_completion.cancelled()
                    and not first_request.done()
                    and not release_first.is_set()
                )
                if not first_pending_after_second:
                    raise RuntimeError("The real first lease did not overlap B's response")
                if second_response.status_code == 429:
                    body = second_response.json()
                    if (
                        not isinstance(body, dict)
                        or body.get("detail")
                        != "Simulation capacity is busy; wait for the current run to finish."
                        or not second_response.headers.get("Retry-After")
                    ):
                        raise RuntimeError("B was not rejected by the actual capacity policy")
                elif second_response.status_code != 200:
                    raise RuntimeError("B returned an unexpected real public response")
            except BaseException as error:
                primary_error = error
                raise
            finally:
                release_first.set()
                try:
                    await drain_owned()
                except BaseException as cleanup_error:
                    if primary_error is not None:
                        raise BaseExceptionGroup(
                            "Public native workflow and cleanup failed",
                            [primary_error, cleanup_error],
                        ) from None
                    raise

    if first_request is None or first_completion is None or second_response is None:
        raise RuntimeError("The complete two-job public workflow was not observed")
    first_response = first_request.result()
    if first_response.status_code != 200:
        raise RuntimeError("The first genuine public native job did not finish successfully")
    expected_jobs = 2 if second_response.status_code == 200 else 1
    with state_lock:
        observed_jobs = sorted(engine_results)
    if (
        offload_calls != expected_jobs
        or len(native_completions) != expected_jobs
        or observed_jobs != list(range(1, expected_jobs + 1))
        or not first_pending_before_second
        or not first_pending_after_second
        or any(not completion.done() or completion.cancelled() for completion in native_completions)
        or any(symbols[name] is not value for name, value in original_symbols.items())
    ):
        raise RuntimeError("The real engine, native completion, or restoration evidence differed")
    observations = {
        "contract": "two_public_principals_native_capacity",
        "first_status": first_response.status_code,
        "second_status": second_response.status_code,
        "distinct_real_users": len(set(user_ids)) == 2,
        "distinct_real_farms": len(set(farm_ids)) == 2,
        "first_native_pending_before_second": first_pending_before_second,
        "first_native_pending_after_second": first_pending_after_second,
        "real_engine_jobs": len(observed_jobs),
        "real_offload_calls": offload_calls,
        "production_native_completions": len(native_completions),
        "all_owned_HTTP_tasks_drained": all(request.done() for request in requests),
        "all_production_completions_successful": all(
            completion.done() and not completion.cancelled() for completion in native_completions
        ),
        "gate_position": "after_real_engine_before_production_native_finally",
    }
    with capsys.disabled():
        print("PUBLIC_NATIVE_CAPACITY " + json.dumps(observations, sort_keys=True), flush=True)
    assert second_response.status_code == 200, (
        "A different farm and user must retain public simulation access while one real native job "
        "owns its lease"
    )
