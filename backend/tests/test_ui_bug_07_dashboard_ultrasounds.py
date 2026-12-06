"""ui-bug-07: the dashboard's Ultrasounds card is a farm-wide breeding fact.

Before this change the card read the caller's own duty scope (task_scope).
ULTRASOUND duties route to the Veterinarian (TASK_CATEGORY_ROLE_MAP), so for
the feeder, cleaner and accountant the card said "No ultrasounds due" (a
factual-looking 0) while the adjacent Kiddings card, a farm-wide
breeding.view section, was withheld; and an auditor holding breeding.view
saw no scan at all although the doe's breeding record names its check date.

Now the card is gated on breeding.view like Kiddings and Cull candidates:
- with breeding.view (the owner implicitly) it counts every pending,
  actionable ULTRASOUND duty on the farm due on or before today + 7, whoever
  the duty is routed to;
- without it the section is withheld: an empty list and a null total, never
  a factual 0.
The fields and their types are unchanged (no contract change).

The other half of the cluster (the Sold stat must never read 0 when the API
dropped SOLD for a caller without animals.view) is a frontend fix; the API
side it relies on is pinned at the end of this file.
"""

from datetime import timedelta
from typing import Any

import httpx

from app.db import get_sessionmaker
from app.models import Task
from app.utils import today

from .conftest import owner_with_farm
from .test_finance_extended import (
    change_status,
    custom_role_id,
    get_dashboard,
    make_animal,
    make_breeding,
    make_buck,
    make_doe,
    preset_role_id,
    worker_headers,
)
from .type_helpers import json_object

# The generated pregnancy check falls due 32 days after the service
# (services.breeding); a service 25 days ago puts the scan at today + 7, the
# last day inside the card's window.
SCAN_LEAD_DAYS = 32


async def _vet_routed_scan(
    client: httpx.AsyncClient, owner: dict[str, str], *, tag: str, days_ago: int = 25
) -> dict[str, Any]:
    """A real service whose generated ULTRASOUND duty routes to the VET role."""
    doe = await make_doe(client, owner, tag=tag)
    buck = await make_buck(client, owner, tag=f"{tag}-BUCK")
    breeding = await make_breeding(
        client, owner, doe["id"], buck["id"], today() - timedelta(days=days_ago)
    )
    owner_dash = await get_dashboard(client, owner)
    scans = [
        row for row in owner_dash["ultrasounds_due"] if row["breeding_record_id"] == breeding["id"]
    ]
    assert len(scans) == 1, owner_dash["ultrasounds_due"]
    scan = scans[0]
    vet_role = await preset_role_id(client, owner, "VET")
    # The premise of the bug: the duty sits on the Veterinarian's board.
    assert scan["assigned_role_id"] == vet_role
    assert scan["assigned_user_id"] is None
    return json_object(scan)


async def test_feeder_cleaner_and_accountant_dashboards_withhold_ultrasounds(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    await _vet_routed_scan(client, owner, tag="UB7-W1")

    for code, email in (
        ("FEEDER", "ub7-feeder@farm.in"),
        ("CLEANER", "ub7-cleaner@farm.in"),
        ("ACCOUNTANT", "ub7-accountant@farm.in"),
    ):
        role = await preset_role_id(client, owner, code)
        headers = await worker_headers(client, owner, role, email)
        dash = await get_dashboard(client, headers)
        # Withheld, not "no ultrasounds due": null total, empty list. Each of
        # these presets holds tasks.view, so before the fix the card read
        # their own (scan-free) duty scope and reported a factual 0.
        assert dash["ultrasounds_due_total"] is None, code
        assert dash["ultrasounds_due"] == [], code
        # The card now follows the same gate as the farm-wide Kiddings card.
        assert dash["kiddings_due_total"] is None, code


async def test_auditor_with_breeding_view_sees_the_vets_scan(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    scan = await _vet_routed_scan(client, owner, tag="UB7-V1")

    viewer_role = await preset_role_id(client, owner, "VIEWER")
    viewer = await worker_headers(client, owner, viewer_role, "ub7-viewer@farm.in")
    dash = await get_dashboard(client, viewer)
    # The auditor holds tasks.view but not tasks.view_all and is not the VET:
    # before the fix the scan was outside its duty scope and the card said 0.
    assert dash["ultrasounds_due_total"] == 1
    assert [row["id"] for row in dash["ultrasounds_due"]] == [scan["id"]]
    row = dash["ultrasounds_due"][0]
    assert row["category"] == "ULTRASOUND"
    assert row["due_date"] == (today() + timedelta(days=7)).isoformat()
    # The task card stays the caller's own board: the VET's scan is not one
    # of the auditor's duties.
    assert dash["todays_tasks_total"] == 0
    assert dash["overdue_tasks_total"] == 0


async def test_breeding_view_alone_shows_the_farm_wide_scan(
    client: httpx.AsyncClient,
) -> None:
    """The gate is breeding.view, not tasks.view: a custom breeding-only role
    sees the scan (it was withheld before), while its task cards stay
    withheld."""
    owner = await owner_with_farm(client)
    scan = await _vet_routed_scan(client, owner, tag="UB7-B1")

    role = await custom_role_id(
        client, owner, "Breeding watcher UB7", ["dashboard.view", "breeding.view"]
    )
    watcher = await worker_headers(client, owner, role, "ub7-breeding@farm.in")
    dash = await get_dashboard(client, watcher)
    assert dash["ultrasounds_due_total"] == 1
    assert [row["id"] for row in dash["ultrasounds_due"]] == [scan["id"]]
    assert dash["todays_tasks_total"] is None
    assert dash["overdue_tasks_total"] is None


async def test_tasks_view_without_breeding_view_withholds_the_scan_card(
    client: httpx.AsyncClient,
) -> None:
    """Even the scan's own routed role is withheld without breeding.view: the
    card is a breeding section now, and the duty stays on that worker's task
    board and task cards."""
    owner = await owner_with_farm(client)
    scan = await _vet_routed_scan(client, owner, tag="UB7-T1", days_ago=SCAN_LEAD_DAYS)

    vet_role = await preset_role_id(client, owner, "VET")
    # Routing is by preset code, so model a misconfigured board directly: the
    # scan sits on a tasks-only custom role that lacks breeding.view.
    role = await custom_role_id(
        client, owner, "Tasks only UB7", ["dashboard.view", "tasks.view", "tasks.complete"]
    )
    worker = await worker_headers(client, owner, role, "ub7-tasks@farm.in")
    async with get_sessionmaker()() as db:
        task = await db.get(Task, scan["id"])
        assert task is not None and task.assigned_role_id == vet_role
        task.assigned_role_id = role
        await db.commit()

    dash = await get_dashboard(client, worker)
    assert dash["ultrasounds_due_total"] is None
    assert dash["ultrasounds_due"] == []
    # It is due today and still on the worker's own board.
    assert [row["id"] for row in dash["todays_tasks"]] == [scan["id"]]


async def test_farm_wide_scan_card_keeps_its_window_status_and_farm_edges(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    in_window = await _vet_routed_scan(client, owner, tag="UB7-E1")  # today + 7
    overdue = await _vet_routed_scan(client, owner, tag="UB7-E2", days_ago=SCAN_LEAD_DAYS + 3)
    # A service 24 days ago puts its scan at today + 8: outside the window.
    doe = await make_doe(client, owner, tag="UB7-E3")
    buck = await make_buck(client, owner, tag="UB7-E3-BUCK")
    await make_breeding(client, owner, doe["id"], buck["id"], today() - timedelta(days=24))

    other_owner = await owner_with_farm(client, email="ub7-other@farm.in", farm_name="Other")
    other_doe = await make_doe(client, other_owner, tag="UB7-O1")
    other_buck = await make_buck(client, other_owner, tag="UB7-O1-BUCK")
    await make_breeding(
        client, other_owner, other_doe["id"], other_buck["id"], today() - timedelta(days=25)
    )

    # A completed scan duty leaves the card.
    done = await _vet_routed_scan(client, owner, tag="UB7-E4")
    async with get_sessionmaker()() as db:
        row = await db.get(Task, done["id"])
        assert row is not None and row.farm_id == farm_id
        row.status = "SKIPPED"
        row.skip_reason = "test fixture"
        row.skipped_at = row.created_at
        await db.commit()

    viewer_role = await preset_role_id(client, owner, "VIEWER")
    viewer = await worker_headers(client, owner, viewer_role, "ub7-edges@farm.in")
    dash = await get_dashboard(client, viewer)
    # Most overdue first, then by due date: the same order the owner sees.
    assert [row["id"] for row in dash["ultrasounds_due"]] == [overdue["id"], in_window["id"]]
    assert dash["ultrasounds_due_total"] == 2
    owner_dash = await get_dashboard(client, owner)
    assert owner_dash["ultrasounds_due"] == dash["ultrasounds_due"]
    assert owner_dash["ultrasounds_due_total"] == 2


async def test_scan_of_a_sold_doe_leaves_the_card(client: httpx.AsyncClient) -> None:
    """The farm-wide read keeps the actionable-duty rule: a scan for a doe who
    has left the herd is not listed even if its duty row lingers."""
    owner = await owner_with_farm(client)
    scan = await _vet_routed_scan(client, owner, tag="UB7-S1")
    async with get_sessionmaker()() as db:
        task = await db.get(Task, scan["id"])
        assert task is not None and task.animal_id is not None
        doe_id = task.animal_id
    await change_status(client, owner, doe_id, "SOLD", sale_price=5000.0)
    async with get_sessionmaker()() as db:
        # Re-open the swept duty to model legacy residue.
        task = await db.get(Task, scan["id"])
        assert task is not None
        task.status = "PENDING"
        task.skipped_at = None
        task.skipped_by_id = None
        task.skip_reason = None
        task.completed_at = None
        task.completed_by_id = None
        await db.commit()

    viewer_role = await preset_role_id(client, owner, "VIEWER")
    viewer = await worker_headers(client, owner, viewer_role, "ub7-sold@farm.in")
    dash = await get_dashboard(client, viewer)
    assert dash["ultrasounds_due_total"] == 0
    assert dash["ultrasounds_due"] == []


async def test_sold_total_is_dropped_without_animals_view(client: httpx.AsyncClient) -> None:
    """The API half the frontend's withheld Sold stat relies on: SOLD is an
    animals.view fact, so the feeder's status_totals carry no SOLD key at all
    (and the frontend must render the withheld marker, never 0)."""
    owner = await owner_with_farm(client)
    goat = await make_animal(
        client,
        owner,
        tag="UB7-SOLD",
        sex="M",
        date_of_birth=(today() - timedelta(days=400)).isoformat(),
    )
    await change_status(client, owner, goat["id"], "SOLD", sale_price=6000.0)
    owner_dash = await get_dashboard(client, owner)
    assert owner_dash["status_totals"].get("SOLD") == 1

    feeder_role = await preset_role_id(client, owner, "FEEDER")
    feeder = await worker_headers(client, owner, feeder_role, "ub7-sold-feeder@farm.in")
    feeder_dash = await get_dashboard(client, feeder)
    assert "SOLD" not in feeder_dash["status_totals"]
    # The herd-summary sentinel the frontend pairs with it.
    assert feeder_dash["total_active"] is None
