"""grp-duties-1 (duties-07 with duties-09), independent tester, round 1.

The tablet change is frontend-only, but it rests on what the API gives the
shed tablet. These tests hold the API to the contract the duty card, the
saved shift and the outbox rely on, through the routes the tablet calls:

- the cleaner's tablet board (``GET /api/tasks?view=worker``) carries the
  verifier's reason on a duty sent back to them, today's or overdue, as the
  verifier typed it (trimmed), and nothing on any other duty (duties-07,
  product-ux-gaps-3);
- a second rejection replaces the reason; the redo clears it, and the done
  duty leaves the tablet board;
- the reason is never blank and never longer than the card shows (255);
- the receipt of the Done the verifier rejected is history on the tablet,
  so the redo is a NEW Idempotency-Key: the server takes it, while a replay
  of the rejected Done's own key answers that earlier Done and leaves the
  sent-back duty open with its reason (duties-09: a stale replay never
  closes a sent-back duty unredone).
"""

from datetime import timedelta

import httpx

from app.utils import today

from .conftest import owner_with_farm
from .test_tasks_extended import iso, make_duty, role_id, worker_headers
from .type_helpers import Headers, JsonObject, json_object, json_objects

NOTE = "Trough still dirty – scrub and refill"

#: The query the tablet's duty board sends (worker/page.tsx taskListParams).
WORKER_BOARD = {
    "view": "worker",
    "active_limit": "200",
    "today_offset": "0",
    "overdue_offset": "0",
}


async def worker_board(client: httpx.AsyncClient, headers: Headers) -> JsonObject:
    resp = await client.get("/api/tasks", params=WORKER_BOARD, headers=headers)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def board_duty(board: JsonObject, task_id: int) -> JsonObject | None:
    rows = json_objects(board["today"]) + json_objects(board["overdue"])
    return next((row for row in rows if row["id"] == task_id), None)


async def cleaning_crew(client: httpx.AsyncClient) -> tuple[Headers, Headers, Headers, int]:
    """Owner, cleaner (the tablet worker) and Cleaner Manager (the verifier),
    plus the Cleaner role's id."""
    owner = await owner_with_farm(client)
    cleaner, _ = await worker_headers(client, owner, "CLEANER", "cleaner@farm.in", "Lakshmi")
    manager, _ = await worker_headers(client, owner, "CLEANER_MANAGER", "cm@farm.in", "Suresh")
    return owner, cleaner, manager, await role_id(client, owner, "CLEANER")


async def complete_with_key(
    client: httpx.AsyncClient, headers: Headers, task_id: int, key: str
) -> httpx.Response:
    return await client.post(
        f"/api/tasks/{task_id}/complete", headers=headers | {"Idempotency-Key": key}
    )


async def send_back(
    client: httpx.AsyncClient, manager: Headers, task_id: int, note: str
) -> httpx.Response:
    return await client.post(f"/api/tasks/{task_id}/reject", json={"note": note}, headers=manager)


async def test_the_tablet_board_carries_the_reason_on_a_sent_back_duty_today_and_overdue(
    client: httpx.AsyncClient,
) -> None:
    owner, cleaner, manager, cleaner_role = await cleaning_crew(client)
    troughs = await make_duty(
        client,
        owner,
        "Clean water troughs in BREEDING pen",
        category="CLEANING",
        assigned_role_id=cleaner_role,
    )
    shed = await make_duty(
        client,
        owner,
        "Lime the shed floor",
        due=today() - timedelta(days=2),
        category="CLEANING",
        assigned_role_id=cleaner_role,
    )
    pen = await make_duty(
        client, owner, "Sweep the kidding pen", category="CLEANING", assigned_role_id=cleaner_role
    )
    for duty in (troughs, shed):
        resp = await complete_with_key(client, cleaner, duty["id"], f"first-{duty['id']}")
        assert resp.status_code == 200, resp.text
    # The verifier's words arrive with stray spaces from the phone keyboard.
    assert (await send_back(client, manager, troughs["id"], f"  {NOTE}  ")).status_code == 200
    assert (
        await send_back(client, manager, shed["id"], "Lime missing near the gate")
    ).status_code == 200

    board = await worker_board(client, cleaner)
    today_ids = [row["id"] for row in json_objects(board["today"])]
    overdue_ids = [row["id"] for row in json_objects(board["overdue"])]
    assert troughs["id"] in today_ids and pen["id"] in today_ids
    assert overdue_ids == [shed["id"]]
    sent_back_today = board_duty(board, troughs["id"])
    sent_back_overdue = board_duty(board, shed["id"])
    fresh = board_duty(board, pen["id"])
    assert sent_back_today is not None and sent_back_overdue is not None and fresh is not None
    assert sent_back_today["status"] == "PENDING"
    assert sent_back_today["verification_note"] == NOTE
    assert sent_back_today["rejected_at"] is not None
    assert sent_back_overdue["status"] == "PENDING"
    assert sent_back_overdue["verification_note"] == "Lime missing near the gate"
    assert fresh["verification_note"] is None
    assert fresh["rejected_at"] is None
    # The tablet's Done stays available: the duty is the cleaner's to redo.
    assert sent_back_today["requires_form"] is False


async def test_a_second_rejection_replaces_the_reason_and_the_redo_clears_it(
    client: httpx.AsyncClient,
) -> None:
    owner, cleaner, manager, cleaner_role = await cleaning_crew(client)
    duty = await make_duty(
        client, owner, "Clean water troughs", category="CLEANING", assigned_role_id=cleaner_role
    )
    assert (await complete_with_key(client, cleaner, duty["id"], "first")).status_code == 200
    assert (await send_back(client, manager, duty["id"], NOTE)).status_code == 200
    assert (await complete_with_key(client, cleaner, duty["id"], "second")).status_code == 200
    assert (
        await send_back(client, manager, duty["id"], "Still a film of algae")
    ).status_code == 200

    row = board_duty(await worker_board(client, cleaner), duty["id"])
    assert row is not None
    assert row["verification_note"] == "Still a film of algae"

    redo = await complete_with_key(client, cleaner, duty["id"], "third")
    assert redo.status_code == 200, redo.text
    assert redo.json()["status"] == "DONE"
    assert redo.json()["verification_note"] is None
    assert board_duty(await worker_board(client, cleaner), duty["id"]) is None


async def test_the_reason_is_never_blank_and_never_longer_than_the_card_takes(
    client: httpx.AsyncClient,
) -> None:
    owner, cleaner, manager, cleaner_role = await cleaning_crew(client)
    duty = await make_duty(
        client, owner, "Clean water troughs", category="CLEANING", assigned_role_id=cleaner_role
    )
    assert (await complete_with_key(client, cleaner, duty["id"], "first")).status_code == 200

    for refused in ("", "   ", "\t\n ", "x" * 256):
        resp = await send_back(client, manager, duty["id"], refused)
        assert resp.status_code == 422, (repr(refused), resp.text)
    longest = ("Scrub the trough again – " * 11)[:255]
    assert len(longest) == 255
    assert (await send_back(client, manager, duty["id"], longest)).status_code == 200
    row = board_duty(await worker_board(client, cleaner), duty["id"])
    assert row is not None
    assert row["verification_note"] == longest.strip()


async def test_a_replay_of_the_rejected_done_never_closes_the_sent_back_duty_and_a_new_key_does(
    client: httpx.AsyncClient,
) -> None:
    owner, cleaner, manager, cleaner_role = await cleaning_crew(client)
    duty = await make_duty(
        client, owner, "Clean water troughs", category="CLEANING", assigned_role_id=cleaner_role
    )
    first = await complete_with_key(client, cleaner, duty["id"], "tablet-first-done")
    assert first.status_code == 200, first.text
    assert (await send_back(client, manager, duty["id"], NOTE)).status_code == 200

    # A replay of the first Done's key (a stale outbox, another tab) answers
    # that earlier Done; it does not redo the sent-back duty.
    replay = await complete_with_key(client, cleaner, duty["id"], "tablet-first-done")
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    row = board_duty(await worker_board(client, cleaner), duty["id"])
    assert row is not None
    assert row["status"] == "PENDING"
    assert row["verification_note"] == NOTE

    # The redo is a new action with a new key, and the server takes it.
    redo = await complete_with_key(client, cleaner, duty["id"], "tablet-redo")
    assert redo.status_code == 200, redo.text
    assert redo.headers.get("Idempotency-Replayed") is None
    assert redo.json()["status"] == "DONE"
    assert board_duty(await worker_board(client, cleaner), duty["id"]) is None
    # Now awaiting the Cleaner Manager's check again, with no stale reason.
    awaiting = await client.get("/api/tasks", params={"view": "awaiting"}, headers=manager)
    assert awaiting.status_code == 200, awaiting.text
    queued = [row for row in json_objects(awaiting.json()["awaiting"]) if row["id"] == duty["id"]]
    assert len(queued) == 1
    assert queued[0]["verification_note"] is None
    assert iso(today()) == queued[0]["due_date"]
