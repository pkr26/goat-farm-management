"""duties-05, independent tester (round 1): ``TaskOut.requires_form`` is the
complete route's own refusal, on every reader of a duty.

The worker tablet now decides from ``requires_form`` whether a duty gets a
Done (fe-worker-offline-3, product-ux-gaps-1). A reader that published a
flag different from what POST /api/tasks/{id}/complete does would either
put back a Done the server refuses (offline the tablet said "Saved" while no
health record or withdrawal date was written, so a goat could be sold inside
its withdrawal) or hide the only way to close a plain duty. These tests build
a farm with every kind of duty the generators make, plus the legacy shapes
the rule names (generated rows that lost their link, manual rows in a form
category), and hold every reader and the route to one answer:

- the tablet board (view=worker) for the vet and the cleaner, the duty
  board's tabs, the single read, the dashboard previews and the purchase
  batch schedule all publish the same flag for a duty;
- a flagged duty's bare complete is refused with the linked-form 409 and
  stays PENDING; an unflagged duty is never refused for that reason;
- the vet closes a flagged duty through the form its button opens;
- the flag is an optional boolean with a false default in the published
  contract, so older clients and replays keep working.
"""

import json
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

from app.db import get_sessionmaker
from app.main import create_app
from app.models import Farm, Task
from app.services.cadence import ensure_cadence_tasks
from app.utils import today

from .conftest import owner_with_farm
from .test_tasks_extended import (
    all_tasks,
    complete_duty,
    get_tabs,
    make_batch,
    make_breeding,
    make_buck,
    make_doe,
    make_duty,
    record_kidding,
    submit_ultrasound,
    worker_headers,
)
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

LINKED_FORM_DETAIL = "Use the linked form to complete this duty"
REPO_ROOT = Path(__file__).resolve().parents[2]


def plan_rule(category: str, *, auto_generated: bool, breeding_record_id: object) -> bool:
    """The rule as the plan and the spec state it (not as the code computes
    it): every VACCINE and DEWORMING duty has a health-form link; a scan or
    kidding duty needs its form when it is linked to a breeding record or
    was generated; nothing else does."""
    if category in ("VACCINE", "DEWORMING"):
        return True
    if category in ("ULTRASOUND", "KIDDING_DUE"):
        return auto_generated or breeding_record_id is not None
    return False


def expected(row: JsonObject) -> bool:
    return plan_rule(
        str(row["category"]),
        auto_generated=bool(row["auto_generated"]),
        breeding_record_id=row["breeding_record_id"],
    )


async def _issue_herd_rounds_next_january(monkeypatch: pytest.MonkeyPatch, farm_id: int) -> None:
    """The CCPP vaccination round, the January deworming round and the
    monthly weighing round, issued by the cadence sweep on a pinned day of the
    next January (they land in the upcoming tab)."""
    frozen = date(today().year + 1, 1, 12)

    def frozen_today(timezone_name: str = "Asia/Kolkata") -> date:
        return frozen

    with monkeypatch.context() as patch:
        patch.setattr("app.services.cadence.today", frozen_today)
        async with get_sessionmaker()() as db:
            farm = await db.get(Farm, farm_id)
            assert farm is not None
            await ensure_cadence_tasks(db, farm)
            await db.commit()


async def _insert_legacy_duty(
    farm_id: int,
    category: str,
    *,
    auto_generated: bool,
    title: str,
    animal_id: int | None = None,
    breeding_record_id: int | None = None,
) -> int:
    """A row no current code path writes: a generated form duty that lost its
    link, or a manual row in a form category (an old import). The rule still
    has to give it one answer."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            due_date=today() - timedelta(days=1),
            category=category,
            auto_generated=auto_generated,
            animal_id=animal_id,
            breeding_record_id=breeding_record_id,
        )
        db.add(task)
        await db.commit()
        return int(task.id)


class Farmyard:
    """Ids of the duties the scenario needs by name."""

    def __init__(self, owner: Headers, batch_id: int, scan_id: int, carrying_id: int) -> None:
        self.owner = owner
        self.batch_id = batch_id
        self.scan_id = scan_id
        self.carrying_id = carrying_id
        self.legacy: dict[str, int] = {}
        self.manual: dict[str, int] = {}


async def _farm_with_every_kind_of_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> Farmyard:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    # A doe 120 days in kid: her pre-kidding ET + TT (VACCINE, one animal),
    # her day-100 pen move and her linked KIDDING_DUE.
    doe = await make_doe(client, owner, tag="D-701")
    buck = await make_buck(client, owner, tag="B-701")
    carried = await make_breeding(client, owner, doe, buck, today() - timedelta(days=120))
    carrying = await submit_ultrasound(client, owner, json_int(carried["id"]), pregnant=True)
    # An open service 40 days back: the pregnancy check (ULTRASOUND, linked)
    # and the heat watch.
    open_doe = await make_doe(client, owner, tag="D-702")
    open_buck = await make_buck(client, owner, tag="B-702")
    scan = await make_breeding(client, owner, open_doe, open_buck, today() - timedelta(days=40))
    # A recorded kidding: the generated WEANING duty and the kids' follow-ups.
    dam = await make_doe(client, owner, tag="D-703")
    sire = await make_buck(client, owner, tag="B-703")
    kidded_service = await make_breeding(client, owner, dam, sire, today() - timedelta(days=160))
    kidded = await submit_ultrasound(client, owner, json_int(kidded_service["id"]), pregnant=True)
    await record_kidding(
        client,
        owner,
        kidded,
        date.fromisoformat(str(kidded["expected_kidding_date"])),
        [{"tag": "K-703", "sex": "F", "birth_weight": 2.6, "status": "ALIVE"}],
    )
    # A purchase batch 10 days into quarantine: batch VACCINE and DEWORMING
    # doses, the QUARANTINE steps and the day-45 release.
    batch_id = await make_batch(client, owner, today() - timedelta(days=10))
    # Herd rounds with no animal or batch, and the weighing round.
    await _issue_herd_rounds_next_january(monkeypatch, farm_id)
    yard = Farmyard(owner, batch_id, json_int(scan["id"]), json_int(carrying["id"]))
    yard.legacy = {
        "generated KIDDING_DUE, link lost": await _insert_legacy_duty(
            farm_id, "KIDDING_DUE", auto_generated=True, title="Kidding due"
        ),
        "generated ULTRASOUND, link lost": await _insert_legacy_duty(
            farm_id, "ULTRASOUND", auto_generated=True, title="Pregnancy check"
        ),
        "manual VACCINE, no target": await _insert_legacy_duty(
            farm_id, "VACCINE", auto_generated=False, title="PPR (old import)"
        ),
        "manual DEWORMING, one animal": await _insert_legacy_duty(
            farm_id,
            "DEWORMING",
            auto_generated=False,
            title="Drench D-702 (old import)",
            animal_id=json_int(open_doe["id"]),
        ),
        "manual KIDDING_DUE, linked": await _insert_legacy_duty(
            farm_id,
            "KIDDING_DUE",
            auto_generated=False,
            title="Kidding D-701 (old import)",
            breeding_record_id=json_int(carrying["id"]),
        ),
        "manual ULTRASOUND, no link": await _insert_legacy_duty(
            farm_id, "ULTRASOUND", auto_generated=False, title="Scan the new does (old import)"
        ),
    }
    for category, title in (
        ("CLEANING", "Scrub the kidding pen"),
        ("FEED", "Top up the mineral lick"),
        ("OTHER", "Fix the gate"),
    ):
        yard.manual[category] = json_int(
            (await make_duty(client, owner, title, category=category))["id"]
        )
    return yard


async def _flag_of(client: httpx.AsyncClient, headers: Headers, task_id: int) -> bool:
    resp = await client.get(f"/api/tasks/{task_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    flag = json_object(resp.json())["requires_form"]
    assert isinstance(flag, bool)
    return flag


async def test_every_reader_publishes_the_same_flag_by_the_plans_rule(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    yard = await _farm_with_every_kind_of_duty(client, monkeypatch)
    owner = yard.owner
    rows = all_tasks(await get_tabs(client, owner))
    by_id = {json_int(row["id"]): row for row in rows}

    # The scenario holds every shape the rule names.
    categories = {(row["category"], expected(row)) for row in rows}
    for needed in (
        ("VACCINE", True),
        ("DEWORMING", True),
        ("ULTRASOUND", True),
        ("KIDDING_DUE", True),
        ("ULTRASOUND", False),
        ("QUARANTINE", False),
        ("WEANING", False),
        ("BUCKET_MOVE", False),
        ("WEIGHING", False),
        ("HEAT_WATCH", False),
        ("CLEANING", False),
        ("FEED", False),
        ("OTHER", False),
    ):
        assert needed in categories, (needed, sorted(categories))
    assert any(
        row["category"] == "VACCINE"
        and row["animal_id"] is None
        and row["purchase_batch_id"] is None
        for row in rows
        if row["auto_generated"]
    ), "no herd-level vaccination round"

    # The duty board: every row by the plan's rule, an explicit boolean.
    for row in rows:
        assert row["requires_form"] is expected(row), row
    legacy = {name: by_id[task_id] for name, task_id in yard.legacy.items()}
    assert legacy["generated KIDDING_DUE, link lost"]["requires_form"] is True
    assert legacy["generated KIDDING_DUE, link lost"]["action_url"] is None
    assert legacy["generated ULTRASOUND, link lost"]["requires_form"] is True
    assert legacy["manual VACCINE, no target"]["requires_form"] is True
    assert legacy["manual DEWORMING, one animal"]["requires_form"] is True
    assert legacy["manual KIDDING_DUE, linked"]["requires_form"] is True
    assert legacy["manual ULTRASOUND, no link"]["requires_form"] is False
    # A form link always means the flag (the tablet's fallback for an answer
    # from before the flag is the link itself).
    for row in rows:
        if row["action_url"] is not None:
            assert row["requires_form"] is True, row

    # The single read agrees with the board for every duty.
    for task_id, row in by_id.items():
        assert await _flag_of(client, owner, task_id) is row["requires_form"], row

    # The vet's tablet board (view=worker) carries the same flag, and holds
    # the form duties the tablet must not offer a Done for.
    vet, _vet_id = await worker_headers(client, owner, "VET", "vet@farm.in", "Vet")
    resp = await client.get("/api/tasks", params={"view": "worker"}, headers=vet)
    assert resp.status_code == 200, resp.text
    vet_board = json_object(resp.json())
    vet_rows = json_objects(vet_board["overdue"]) + json_objects(vet_board["today"])
    assert {row["category"] for row in vet_rows if row["requires_form"]} >= {
        "VACCINE",
        "DEWORMING",
        "ULTRASOUND",
    }, vet_rows
    for row in vet_rows:
        assert row["requires_form"] is by_id[json_int(row["id"])]["requires_form"], row
        assert row["requires_form"] is expected(row), row

    # The cleaner's tablet: heat watches and cleaning, none of them a form duty.
    cleaner, _cleaner_id = await worker_headers(client, owner, "CLEANER", "clean@farm.in", "Raju")
    resp = await client.get("/api/tasks", params={"view": "worker"}, headers=cleaner)
    assert resp.status_code == 200, resp.text
    cleaner_board = json_object(resp.json())
    cleaner_rows = json_objects(cleaner_board["overdue"]) + json_objects(cleaner_board["today"])
    assert any(row["category"] == "HEAT_WATCH" for row in cleaner_rows), cleaner_rows
    for row in cleaner_rows:
        assert row["requires_form"] is False, row

    # The dashboard's previews, the pregnancy checks included.
    resp = await client.get("/api/dashboard", headers=owner)
    assert resp.status_code == 200, resp.text
    dashboard = json_object(resp.json())
    previews = (
        json_objects(dashboard["todays_tasks"])
        + json_objects(dashboard["overdue_tasks"])
        + json_objects(dashboard["ultrasounds_due"])
    )
    scan_rows = [
        row for row in json_objects(dashboard["ultrasounds_due"]) if row["breeding_record_id"]
    ]
    assert scan_rows, dashboard["ultrasounds_due"]
    assert previews
    for row in previews:
        assert row["requires_form"] is by_id[json_int(row["id"])]["requires_form"], row

    # The purchase batch's quarantine schedule (the owner holds tasks.view).
    resp = await client.get(f"/api/purchases/{yard.batch_id}", headers=owner)
    assert resp.status_code == 200, resp.text
    schedule = json_objects(json_object(resp.json())["tasks"])
    assert {row["category"] for row in schedule if row["requires_form"]} >= {
        "VACCINE",
        "DEWORMING",
    }, schedule
    for row in schedule:
        assert row["requires_form"] is by_id[json_int(row["id"])]["requires_form"], row


async def test_the_route_refuses_exactly_the_flagged_duties(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever the board says, the route does: a flagged duty answers a bare
    complete with the linked-form 409 (due or not, generated or old manual)
    and stays open; an unflagged one is never refused for that reason, and
    the plain manual ones close."""
    yard = await _farm_with_every_kind_of_duty(client, monkeypatch)
    owner = yard.owner
    rows = [row for row in all_tasks(await get_tabs(client, owner)) if row["status"] == "PENDING"]
    flagged = [row for row in rows if row["requires_form"]]
    plain = [row for row in rows if not row["requires_form"]]
    assert flagged and plain

    # The flagged ones first: a refusal changes nothing.
    for row in flagged:
        resp = await complete_duty(client, owner, json_int(row["id"]))
        assert resp.status_code == 409, (row, resp.text)
        assert resp.json()["detail"] == LINKED_FORM_DETAIL, row
    after = {json_int(row["id"]): row for row in all_tasks(await get_tabs(client, owner))}
    for row in flagged:
        assert after[json_int(row["id"])]["status"] == "PENDING", row
        assert after[json_int(row["id"])]["completed_at"] is None, row

    # The unflagged ones: whatever else stops a duty (not due yet, the
    # weighing round's missing weights), never the linked form.
    must_close = set(yard.manual.values()) | {yard.legacy["manual ULTRASOUND, no link"]}
    for row in plain:
        task_id = json_int(row["id"])
        resp = await complete_duty(client, owner, task_id)
        assert resp.status_code < 500, (row, resp.text)
        if resp.status_code != 200:
            assert resp.json().get("detail") != LINKED_FORM_DETAIL, (row, resp.text)
        if task_id in must_close:
            assert resp.status_code == 200, (row, resp.text)
            assert resp.json()["requires_form"] is False
            assert resp.json()["status"] in ("DONE", "VERIFIED")


async def test_a_replayed_bare_complete_is_refused_the_same_way(
    client: httpx.AsyncClient,
) -> None:
    """A tablet that saved a Done before this release replays it with its
    original Idempotency-Key: every replay gets the same refusal, and the
    duty stays open for its form."""
    owner = await owner_with_farm(client)
    open_doe = await make_doe(client, owner, tag="D-801")
    open_buck = await make_buck(client, owner, tag="B-801")
    scan = await make_breeding(client, owner, open_doe, open_buck, today() - timedelta(days=40))
    row = next(
        row
        for row in all_tasks(await get_tabs(client, owner))
        if row["category"] == "ULTRASOUND" and row["breeding_record_id"] == scan["id"]
    )
    assert row["requires_form"] is True
    key = {"Idempotency-Key": "duties05-tablet-replay-0001"}
    for _attempt in range(3):
        resp = await client.post(f"/api/tasks/{row['id']}/complete", headers=owner | key)
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"] == LINKED_FORM_DETAIL
        assert resp.headers.get("Idempotency-Replayed") is None
    read = await client.get(f"/api/tasks/{row['id']}", headers=owner)
    assert read.status_code == 200, read.text
    assert read.json()["status"] == "PENDING"
    assert read.json()["requires_form"] is True


async def test_the_vet_closes_a_flagged_duty_through_the_form_its_button_opens(
    client: httpx.AsyncClient,
) -> None:
    """The tablet's only action on a flagged duty is its Record button. For
    the role these duties go to, that path works end to end: the bare Done is
    refused, the scan and kidding forms close the duty, and the closed duty
    leaves the tablet board with its flag unchanged."""
    owner = await owner_with_farm(client)
    vet, vet_id = await worker_headers(client, owner, "VET", "vet@farm.in", "Vet")
    open_doe = await make_doe(client, owner, tag="D-901")
    open_buck = await make_buck(client, owner, tag="B-901")
    scan = await make_breeding(client, owner, open_doe, open_buck, today() - timedelta(days=40))
    dam = await make_doe(client, owner, tag="D-902")
    sire = await make_buck(client, owner, tag="B-902")
    served = await make_breeding(client, owner, dam, sire, today() - timedelta(days=160))
    carrying = await submit_ultrasound(client, owner, json_int(served["id"]), pregnant=True)

    async def tablet_rows() -> dict[int, JsonObject]:
        resp = await client.get("/api/tasks", params={"view": "worker"}, headers=vet)
        assert resp.status_code == 200, resp.text
        board = json_object(resp.json())
        return {
            json_int(row["id"]): row
            for row in json_objects(board["overdue"]) + json_objects(board["today"])
        }

    board = await tablet_rows()
    scan_duty = next(
        row
        for row in board.values()
        if row["category"] == "ULTRASOUND" and row["breeding_record_id"] == scan["id"]
    )
    assert scan_duty["requires_form"] is True
    assert scan_duty["action_url"] == f"/breeding/{scan['id']}/ultrasound"
    refused = await complete_duty(client, vet, json_int(scan_duty["id"]))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == LINKED_FORM_DETAIL

    # The scan form (what "Record scan result" opens) closes it.
    await submit_ultrasound(client, vet, json_int(scan["id"]), pregnant=True)
    closed = await client.get(f"/api/tasks/{scan_duty['id']}", headers=owner)
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "DONE"
    assert closed.json()["completed_by_id"] == vet_id
    assert closed.json()["requires_form"] is True
    assert json_int(scan_duty["id"]) not in await tablet_rows()

    # The kidding form (what "Record kidding" opens) closes the kidding duty.
    kidding_duty = next(
        row
        for row in all_tasks(await get_tabs(client, owner))
        if row["category"] == "KIDDING_DUE" and row["breeding_record_id"] == carrying["id"]
    )
    assert kidding_duty["requires_form"] is True
    assert json_int(kidding_duty["id"]) in await tablet_rows()
    refused = await complete_duty(client, vet, json_int(kidding_duty["id"]))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == LINKED_FORM_DETAIL
    await record_kidding(
        client,
        vet,
        carrying,
        date.fromisoformat(str(carrying["expected_kidding_date"])),
        [{"tag": "K-902", "sex": "F", "birth_weight": 2.7, "status": "ALIVE"}],
    )
    closed = await client.get(f"/api/tasks/{kidding_duty['id']}", headers=owner)
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] != "PENDING"
    assert closed.json()["requires_form"] is True


async def test_verify_and_reject_answers_carry_the_flag_too(client: httpx.AsyncClient) -> None:
    """Every TaskOut the API sends has the flag: a cleaning duty's complete,
    verify and reject answers (the board renders their rows) say false."""
    owner = await owner_with_farm(client)
    cleaner, _cleaner_id = await worker_headers(client, owner, "CLEANER", "clean@farm.in", "Raju")
    cleaner_role = next(
        role["id"]
        for role in (await client.get("/api/team", headers=owner)).json()["roles"]
        if role["code"] == "CLEANER"
    )
    first = await make_duty(
        client, owner, "Scrub pen 1", category="CLEANING", assigned_role_id=cleaner_role
    )
    second = await make_duty(
        client, owner, "Scrub pen 2", category="CLEANING", assigned_role_id=cleaner_role
    )
    for duty in (first, second):
        done = await complete_duty(client, cleaner, json_int(duty["id"]))
        assert done.status_code == 200, done.text
        assert done.json()["requires_form"] is False
    verified = await client.post(f"/api/tasks/{first['id']}/verify", headers=owner)
    assert verified.status_code == 200, verified.text
    assert verified.json()["requires_form"] is False
    rejected = await client.post(
        f"/api/tasks/{second['id']}/reject",
        json={"note": "Corners still wet"},
        headers=owner,
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["requires_form"] is False
    assert rejected.json()["status"] == "PENDING"


def test_the_published_contract_adds_an_optional_flag_with_a_false_default() -> None:
    """Additive only: an older client that never reads the field, and a
    replayed answer stored before it existed, both stay valid."""
    committed = json.loads((REPO_ROOT / "shared" / "openapi.json").read_text(encoding="utf-8"))
    live = create_app().openapi()
    for spec in (committed, live):
        task_out = spec["components"]["schemas"]["TaskOut"]
        assert task_out["properties"]["requires_form"] == {
            "type": "boolean",
            "title": "Requires Form",
            "default": False,
        }
        assert "requires_form" not in task_out.get("required", [])
        # The flag sits beside the link it is derived from.
        assert "action_url" in task_out["properties"]
    # The quarantine schedule's non-attributed row is not a TaskOut and
    # carries no duty actions.
    schedule_row = committed["components"]["schemas"]["QuarantineScheduleTaskOut"]
    assert "requires_form" not in schedule_row["properties"]
