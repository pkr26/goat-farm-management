"""ui-bug-07, independent verification: the dashboard's Ultrasounds card is a
farm-wide breeding section, and SOLD stays an animals.view fact.

Spec (authoritative): with breeding.view (the owner implicitly) the card holds
every pending, actionable ULTRASOUND duty on the farm due on or before
today + 7 (overdue included), whoever it is routed to; without breeding.view it
is withheld (an empty list and a null total, never a factual 0). The task
cards (todays/overdue) keep following the caller's own duty board.

These tests aim at what the implementer's own file does not pin:
- every seeded preset, derived from ``ROLE_PRESETS`` (so a preset edit cannot
  silently flip a role's card), against the owner's farm-wide list;
- the window, ordering and status edges against a pinned farm day, with
  duties of other categories (heat watch, kidding due) due the same days;
- the preview cap with an exact farm-wide total;
- a scan named to one vet, seen by a second vet, the manager and the auditor,
  while each worker's task cards stay their own board;
- a generated scan with no routed role (a farm whose VET role is gone);
- a breeding.view grant revoked between two reads;
- one user who is a worker on one farm and the owner of another.
"""

from datetime import date, timedelta
from typing import Any

import httpx
import pytest

from app.api import dashboard as dashboard_api
from app.api.dashboard import DASHBOARD_PREVIEW_LIMIT
from app.db import get_sessionmaker
from app.models import Task, TaskCategory, TaskStatus
from app.permissions import ROLE_PRESETS
from app.utils import today, utcnow

from .conftest import create_farm, owner_with_farm, provisioned_worker_login
from .test_finance_extended import (
    WORKER_PW,
    change_status,
    custom_role_id,
    get_dashboard,
    make_animal,
    make_breeding,
    make_buck,
    make_doe,
    preset_role_id,
)
from .type_helpers import json_int, json_object

# A fixed farm day for the window tests: the dashboard's own clock is pinned
# to it, and every duty those tests insert is dated relative to it, so they do
# not depend on the real calendar.
PINNED_DAY = date(2026, 12, 6)
# The spec's window: pending scans due on or before today + 7.
WINDOW_DAYS = 7


def _pinned_today(timezone_name: str = "Asia/Kolkata") -> date:
    del timezone_name
    return PINNED_DAY


@pytest.fixture
def pinned_dashboard_day(monkeypatch: pytest.MonkeyPatch) -> date:
    monkeypatch.setattr(dashboard_api, "today", _pinned_today)
    return PINNED_DAY


async def _worker(
    client: httpx.AsyncClient, owner: dict[str, str], role_id: int, email: str
) -> tuple[dict[str, str], int]:
    """Provision a worker in ``role_id``; returns (farm headers, user id)."""
    resp = await client.post(
        "/api/team/workers",
        json={"name": "Worker", "email": email, "password": WORKER_PW, "role_id": role_id},
        headers=owner,
    )
    assert resp.status_code == 201, resp.text
    headers, user_id = await provisioned_worker_login(client, email, WORKER_PW)
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}, json_int(user_id)


async def _insert_duties(
    farm_id: int,
    rows: list[dict[str, Any]],
) -> list[int]:
    """Insert duty rows directly (unlinked, so they stay actionable without an
    animal). Each row may set due_date, category, status, assigned_role_id and
    assigned_user_id; ids come back in input order."""
    ids: list[int] = []
    async with get_sessionmaker()() as db:
        tasks: list[Task] = []
        for row in rows:
            status = str(row.get("status", TaskStatus.PENDING.value))
            task = Task(
                farm_id=farm_id,
                title=str(row.get("title", "Pregnancy check (fixture)")),
                title_args={},
                due_date=row["due_date"],
                category=str(row.get("category", TaskCategory.ULTRASOUND.value)),
                status=status,
                auto_generated=True,
                assigned_role_id=row.get("assigned_role_id"),
                assigned_user_id=row.get("assigned_user_id"),
            )
            if status == TaskStatus.DONE.value:
                task.completed_at = utcnow()
            if status == TaskStatus.SKIPPED.value:
                task.skipped_at = utcnow()
                task.skip_reason = "fixture"
            db.add(task)
            tasks.append(task)
        await db.flush()
        ids = [task.id for task in tasks]
        await db.commit()
    return ids


async def _generated_scan(
    client: httpx.AsyncClient, owner: dict[str, str], *, tag: str, days_ago: int = 27
) -> dict[str, Any]:
    """A real service; its generated ULTRASOUND duty (due 32 days after the
    service) falls inside the card's window. Returns the owner's row."""
    doe = await make_doe(client, owner, tag=tag)
    buck = await make_buck(client, owner, tag=f"{tag}-BK")
    breeding = await make_breeding(
        client, owner, doe["id"], buck["id"], today() - timedelta(days=days_ago)
    )
    owner_dash = await get_dashboard(client, owner)
    rows = [r for r in owner_dash["ultrasounds_due"] if r["breeding_record_id"] == breeding["id"]]
    assert len(rows) == 1, owner_dash["ultrasounds_due"]
    return json_object(rows[0])


def _ids(rows: list[dict[str, Any]]) -> list[int]:
    return [json_int(row["id"]) for row in rows]


# ---------------------------------------------------------------------------
# 1. Every preset: the card follows breeding.view, and SOLD follows animals.view
# ---------------------------------------------------------------------------


async def test_every_preset_sees_the_farm_wide_scan_iff_it_holds_breeding_view(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="ub7i-matrix@farm.in")
    scan = await _generated_scan(client, owner, tag="UB7I-M1")
    sold_goat = await make_animal(
        client,
        owner,
        tag="UB7I-M-SOLD",
        sex="M",
        date_of_birth=(today() - timedelta(days=400)).isoformat(),
    )
    await change_status(client, owner, sold_goat["id"], "SOLD", sale_price=6000.0)
    owner_dash = await get_dashboard(client, owner)
    assert owner_dash["ultrasounds_due_total"] == 1
    assert _ids(owner_dash["ultrasounds_due"]) == [scan["id"]]
    vet_role = await preset_role_id(client, owner, "VET")
    assert scan["assigned_role_id"] == vet_role

    breeding_viewers: set[str] = set()
    for index, preset in enumerate(ROLE_PRESETS):
        code = preset["code"]
        perms = set(preset["permissions"])
        role_id = await preset_role_id(client, owner, code)
        headers, _uid = await _worker(client, owner, role_id, f"ub7i-matrix-{index}@farm.in")
        dash = await get_dashboard(client, headers)
        if "breeding.view" in perms:
            breeding_viewers.add(code)
            # Exactly the owner's farm-wide list, whoever the scan routes to.
            assert dash["ultrasounds_due_total"] == 1, code
            assert dash["ultrasounds_due"] == owner_dash["ultrasounds_due"], code
            # The neighbouring farm-wide breeding card is shown on the same gate.
            assert dash["kiddings_due_total"] == 0, code
        else:
            assert dash["ultrasounds_due_total"] is None, code
            assert dash["ultrasounds_due"] == [], code
            assert dash["kiddings_due_total"] is None, code
        # The Sold figure the frontend reads: present for animals.view
        # holders, absent (never a 0) for everyone else.
        if "animals.view" in perms:
            assert dash["status_totals"].get("SOLD") == 1, code
            assert dash["total_active"] is not None, code
        else:
            assert "SOLD" not in dash["status_totals"], code
            assert dash["total_active"] is None, code
            assert dash["recent_weights_total"] is None, code
    # The seeded preset table as the spec describes it: the manager, the vet
    # and the read-only auditor hold breeding.view; the feeder, cleaner and
    # accountant do not.
    assert {"MANAGER", "VET", "VIEWER"} <= breeding_viewers
    assert not {"FEEDER", "CLEANER", "ACCOUNTANT"} & breeding_viewers


# ---------------------------------------------------------------------------
# 2. Window, order and status edges on a pinned farm day
# ---------------------------------------------------------------------------


async def test_window_order_and_status_edges_on_a_pinned_farm_day(
    client: httpx.AsyncClient, pinned_dashboard_day: date
) -> None:
    owner = await owner_with_farm(client, email="ub7i-window@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    vet_role = await preset_role_id(client, owner, "VET")
    day = pinned_dashboard_day
    edge = day + timedelta(days=WINDOW_DAYS)
    (
        long_overdue,
        yesterday,
        today_a,
        today_b,
        last_day,
        past_edge,
        done,
        skipped,
        heat_watch,
        kidding_due,
        other,
    ) = await _insert_duties(
        farm_id,
        [
            {"due_date": day - timedelta(days=60), "assigned_role_id": vet_role},
            {"due_date": day - timedelta(days=1), "assigned_role_id": vet_role},
            {"due_date": day, "assigned_role_id": vet_role},
            {"due_date": day, "assigned_role_id": vet_role},
            {"due_date": edge, "assigned_role_id": vet_role},
            {"due_date": edge + timedelta(days=1), "assigned_role_id": vet_role},
            {"due_date": day, "assigned_role_id": vet_role, "status": "DONE"},
            {"due_date": day, "assigned_role_id": vet_role, "status": "SKIPPED"},
            {
                "due_date": day,
                "assigned_role_id": vet_role,
                "category": TaskCategory.HEAT_WATCH.value,
            },
            {
                "due_date": day,
                "assigned_role_id": vet_role,
                "category": TaskCategory.KIDDING_DUE.value,
            },
            {"due_date": day, "assigned_role_id": vet_role, "category": "OTHER"},
        ],
    )
    del past_edge, done, skipped, heat_watch, kidding_due, other

    viewer_role = await preset_role_id(client, owner, "VIEWER")
    viewer, _uid = await _worker(client, owner, viewer_role, "ub7i-window-viewer@farm.in")
    expected = [long_overdue, yesterday, today_a, today_b, last_day]
    viewer_dash = await get_dashboard(client, viewer)
    assert _ids(viewer_dash["ultrasounds_due"]) == expected
    assert viewer_dash["ultrasounds_due_total"] == len(expected)
    assert {row["category"] for row in viewer_dash["ultrasounds_due"]} == {"ULTRASOUND"}
    assert {row["status"] for row in viewer_dash["ultrasounds_due"]} == {"PENDING"}
    # The auditor's own board holds none of the vet's duties.
    assert viewer_dash["todays_tasks_total"] == 0
    assert viewer_dash["overdue_tasks_total"] == 0

    owner_dash = await get_dashboard(client, owner)
    assert owner_dash["ultrasounds_due"] == viewer_dash["ultrasounds_due"]
    assert owner_dash["ultrasounds_due_total"] == len(expected)

    # A repeat read is identical (deterministic order, no side effects).
    again = await get_dashboard(client, viewer)
    assert again["ultrasounds_due"] == viewer_dash["ultrasounds_due"]
    assert again["ultrasounds_due_total"] == viewer_dash["ultrasounds_due_total"]


async def test_empty_farm_reads_a_factual_zero_only_with_breeding_view(
    client: httpx.AsyncClient, pinned_dashboard_day: date
) -> None:
    owner = await owner_with_farm(client, email="ub7i-empty@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    vet_role = await preset_role_id(client, owner, "VET")
    # Only a scan past the window and a finished one: nothing due.
    await _insert_duties(
        farm_id,
        [
            {"due_date": pinned_dashboard_day + timedelta(days=8), "assigned_role_id": vet_role},
            {"due_date": pinned_dashboard_day, "assigned_role_id": vet_role, "status": "DONE"},
        ],
    )
    viewer_role = await preset_role_id(client, owner, "VIEWER")
    viewer, _uid = await _worker(client, owner, viewer_role, "ub7i-empty-viewer@farm.in")
    viewer_dash = await get_dashboard(client, viewer)
    # Allowed to know, and truly none due: a real 0.
    assert viewer_dash["ultrasounds_due_total"] == 0
    assert viewer_dash["ultrasounds_due"] == []

    cleaner_role = await preset_role_id(client, owner, "CLEANER")
    cleaner, _uid = await _worker(client, owner, cleaner_role, "ub7i-empty-cleaner@farm.in")
    cleaner_dash = await get_dashboard(client, cleaner)
    # Not allowed to know: withheld, even though the answer would be 0.
    assert cleaner_dash["ultrasounds_due_total"] is None
    assert cleaner_dash["ultrasounds_due"] == []


# ---------------------------------------------------------------------------
# 3. The preview cap keeps an exact farm-wide total
# ---------------------------------------------------------------------------


async def test_farm_wide_scans_cap_at_the_preview_limit_with_an_exact_total(
    client: httpx.AsyncClient, pinned_dashboard_day: date
) -> None:
    owner = await owner_with_farm(client, email="ub7i-cap@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    vet_role = await preset_role_id(client, owner, "VET")
    count = DASHBOARD_PREVIEW_LIMIT + 3
    ids = await _insert_duties(
        farm_id,
        [
            {
                "due_date": pinned_dashboard_day - timedelta(days=index % 9),
                "assigned_role_id": vet_role,
            }
            for index in range(count)
        ],
    )
    viewer_role = await preset_role_id(client, owner, "VIEWER")
    viewer, _uid = await _worker(client, owner, viewer_role, "ub7i-cap-viewer@farm.in")
    dash = await get_dashboard(client, viewer)
    assert dash["ultrasounds_due_total"] == count
    assert len(dash["ultrasounds_due"]) == DASHBOARD_PREVIEW_LIMIT
    # Most overdue first, ties by id: the preview is the head of that order.
    due_by_id = {
        task_id: pinned_dashboard_day - timedelta(days=index % 9)
        for index, task_id in enumerate(ids)
    }
    expected = sorted(ids, key=lambda task_id: (due_by_id[task_id], task_id))
    assert _ids(dash["ultrasounds_due"]) == expected[:DASHBOARD_PREVIEW_LIMIT]
    assert dash["preview_limit"] == DASHBOARD_PREVIEW_LIMIT


# ---------------------------------------------------------------------------
# 4. A scan named to one vet: farm-wide card, own task cards
# ---------------------------------------------------------------------------


async def test_a_scan_named_to_one_vet_reaches_the_other_breeding_viewers_cards_only(
    client: httpx.AsyncClient, pinned_dashboard_day: date
) -> None:
    owner = await owner_with_farm(client, email="ub7i-named@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    vet_role = await preset_role_id(client, owner, "VET")
    vet_a, vet_a_id = await _worker(client, owner, vet_role, "ub7i-named-vet-a@farm.in")
    vet_b, _vet_b_id = await _worker(client, owner, vet_role, "ub7i-named-vet-b@farm.in")
    manager_role = await preset_role_id(client, owner, "MANAGER")
    manager, _uid = await _worker(client, owner, manager_role, "ub7i-named-manager@farm.in")
    viewer_role = await preset_role_id(client, owner, "VIEWER")
    viewer, _uid = await _worker(client, owner, viewer_role, "ub7i-named-viewer@farm.in")

    (scan_id,) = await _insert_duties(
        farm_id,
        [
            {
                "due_date": pinned_dashboard_day,
                "assigned_role_id": vet_role,
                "assigned_user_id": vet_a_id,
            }
        ],
    )

    for who, headers in (
        ("vet A", vet_a),
        ("vet B", vet_b),
        ("manager", manager),
        ("auditor", viewer),
        ("owner", owner),
    ):
        dash = await get_dashboard(client, headers)
        assert dash["ultrasounds_due_total"] == 1, who
        assert _ids(dash["ultrasounds_due"]) == [scan_id], who

    # The task cards still follow each caller's own board: the named vet and
    # the team-wide manager (tasks.view_all) have it due today; the second
    # vet (the assignee is active, so no role fallback) and the auditor do not.
    assert _ids((await get_dashboard(client, vet_a))["todays_tasks"]) == [scan_id]
    assert _ids((await get_dashboard(client, manager))["todays_tasks"]) == [scan_id]
    assert (await get_dashboard(client, vet_b))["todays_tasks_total"] == 0
    assert (await get_dashboard(client, viewer))["todays_tasks_total"] == 0


# ---------------------------------------------------------------------------
# 5. A generated scan with no routed role
# ---------------------------------------------------------------------------


async def test_a_generated_scan_with_no_routed_role_is_still_a_farm_wide_scan(
    client: httpx.AsyncClient, pinned_dashboard_day: date
) -> None:
    """A farm whose VET role row is gone generates the scan unassigned
    (services._common._default_role_id_for_category returns None). It is
    still a pending pregnancy check on the farm, so the breeding card lists it
    for every breeding.view holder, while it stays off the workers' boards."""
    owner = await owner_with_farm(client, email="ub7i-unrouted@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    (scan_id,) = await _insert_duties(farm_id, [{"due_date": pinned_dashboard_day}])
    async with get_sessionmaker()() as db:
        task = await db.get(Task, scan_id)
        assert task is not None
        assert task.assigned_role_id is None and task.assigned_user_id is None

    viewer_role = await preset_role_id(client, owner, "VIEWER")
    viewer, _uid = await _worker(client, owner, viewer_role, "ub7i-unrouted-viewer@farm.in")
    manager_role = await preset_role_id(client, owner, "MANAGER")
    manager, _uid = await _worker(client, owner, manager_role, "ub7i-unrouted-mgr@farm.in")
    for who, headers in (("auditor", viewer), ("manager", manager), ("owner", owner)):
        dash = await get_dashboard(client, headers)
        assert _ids(dash["ultrasounds_due"]) == [scan_id], who
        assert dash["ultrasounds_due_total"] == 1, who
    # Not on the manager's team board (an unassigned duty is owner-visible).
    assert (await get_dashboard(client, manager))["todays_tasks_total"] == 0
    assert _ids((await get_dashboard(client, owner))["todays_tasks"]) == [scan_id]


# ---------------------------------------------------------------------------
# 6. A breeding.view grant revoked between two reads
# ---------------------------------------------------------------------------


async def test_revoking_breeding_view_withholds_the_card_on_the_next_read(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="ub7i-revoke@farm.in")
    scan = await _generated_scan(client, owner, tag="UB7I-R1")
    role_id = await custom_role_id(
        client,
        owner,
        "Breeding clerk UB7I",
        ["dashboard.view", "breeding.view", "tasks.view", "tasks.complete"],
    )
    clerk, _uid = await _worker(client, owner, role_id, "ub7i-revoke-clerk@farm.in")
    before = await get_dashboard(client, clerk)
    assert before["ultrasounds_due_total"] == 1
    assert _ids(before["ultrasounds_due"]) == [scan["id"]]

    team = await client.get("/api/team", headers=owner)
    assert team.status_code == 200, team.text
    role = next(r for r in team.json()["roles"] if r["id"] == role_id)
    resp = await client.put(
        f"/api/team/roles/{role_id}",
        json={
            "name": role["name"],
            "permissions": ["dashboard.view", "tasks.view", "tasks.complete"],
            "expected_revision": role["revision"],
        },
        headers=owner,
    )
    assert resp.status_code == 200, resp.text

    after = await get_dashboard(client, clerk)
    assert after["ultrasounds_due_total"] is None
    assert after["ultrasounds_due"] == []
    # Still a tasks.view holder: its own (scan-free) task cards stay factual.
    assert after["todays_tasks_total"] == 0

    # And granting it back restores the farm-wide list.
    team = await client.get("/api/team", headers=owner)
    role = next(r for r in team.json()["roles"] if r["id"] == role_id)
    resp = await client.put(
        f"/api/team/roles/{role_id}",
        json={
            "name": role["name"],
            "permissions": ["dashboard.view", "breeding.view"],
            "expected_revision": role["revision"],
        },
        headers=owner,
    )
    assert resp.status_code == 200, resp.text
    restored = await get_dashboard(client, clerk)
    assert _ids(restored["ultrasounds_due"]) == [scan["id"]]
    assert restored["todays_tasks_total"] is None


# ---------------------------------------------------------------------------
# 7. Tenancy: one user, a worker on one farm and the owner of another
# ---------------------------------------------------------------------------


async def test_each_farm_shows_its_own_scans_to_a_user_on_two_farms(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client, email="ub7i-ten-a@farm.in", farm_name="Farm A")
    scan_a = await _generated_scan(client, owner_a, tag="UB7I-TA")
    viewer_role = await preset_role_id(client, owner_a, "VIEWER")
    auditor_on_a, _uid = await _worker(client, owner_a, viewer_role, "ub7i-ten-aud@farm.in")

    owner_b = await owner_with_farm(client, email="ub7i-ten-b@farm.in", farm_name="Farm B")
    scan_b = await _generated_scan(client, owner_b, tag="UB7I-TB")
    assert scan_a["id"] != scan_b["id"]

    on_a = await get_dashboard(client, auditor_on_a)
    assert _ids(on_a["ultrasounds_due"]) == [scan_a["id"]]
    assert on_a["ultrasounds_due_total"] == 1

    # The auditor's account starts a farm of its own: that farm's card is its
    # own (empty), and farm A's scan does not follow the user there.
    bare = {"Authorization": auditor_on_a["Authorization"]}
    own_farm = await create_farm(client, bare, "Auditor's own farm")
    on_own = await get_dashboard(client, own_farm)
    assert on_own["ultrasounds_due_total"] == 0
    assert on_own["ultrasounds_due"] == []

    # Farm B is not the auditor's farm at all.
    resp = await client.get("/api/dashboard", headers=bare | {"X-Farm-Id": owner_b["X-Farm-Id"]})
    assert resp.status_code in (403, 404), resp.text

    # And farm B's owner sees only farm B's scan.
    on_b = await get_dashboard(client, owner_b)
    assert _ids(on_b["ultrasounds_due"]) == [scan_b["id"]]


# ---------------------------------------------------------------------------
# 8. The scan's own vet still sees its card and its task cards
# ---------------------------------------------------------------------------


async def test_the_vet_keeps_its_scan_on_the_card_and_on_its_board(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="ub7i-vet@farm.in")
    # A service 32 days ago: the generated scan is due today.
    scan = await _generated_scan(client, owner, tag="UB7I-V1", days_ago=32)
    vet_role = await preset_role_id(client, owner, "VET")
    vet, _uid = await _worker(client, owner, vet_role, "ub7i-vet-vet@farm.in")
    dash = await get_dashboard(client, vet)
    assert _ids(dash["ultrasounds_due"]) == [scan["id"]]
    assert dash["ultrasounds_due_total"] == 1
    row = dash["ultrasounds_due"][0]
    # The row still carries the form link the vet's "Record result" opens.
    assert row["action_url"] == f"/breeding/{scan['breeding_record_id']}/ultrasound"
    assert scan["id"] in _ids(dash["todays_tasks"])

    # A dead doe's scan leaves the card for everyone (the farm-wide read keeps
    # the actionable-duty rule); the status change sweeps the duty itself.
    async with get_sessionmaker()() as db:
        task = await db.get(Task, scan["id"])
        assert task is not None and task.animal_id is not None
        doe_id = task.animal_id
    await change_status(client, owner, doe_id, "DEAD")
    for headers in (vet, owner):
        after = await get_dashboard(client, headers)
        assert after["ultrasounds_due"] == []
        assert after["ultrasounds_due_total"] == 0
