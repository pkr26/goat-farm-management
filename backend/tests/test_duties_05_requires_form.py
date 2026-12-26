"""duties-05: TaskOut.requires_form, the server's one rule for duties that
close only through their record form (fe-worker-offline-3, product-ux-gaps-1).

The tablet showed a bare Done on vaccination, deworming, pregnancy-scan and
kidding duties, which POST /api/tasks/{id}/complete always refuses; offline it
said "Saved" while no health record or withdrawal date was ever written. The
board now reads ``requires_form`` instead of guessing: it is computed by
``api._shared.task_requires_form``, the same predicate the complete route
refuses with, so the flag and the 409 can never disagree.

- true: every VACCINE and DEWORMING duty (one animal, a purchase batch, a herd
  round), a linked ULTRASOUND or KIDDING_DUE, and a generated KIDDING_DUE or
  ULTRASOUND that lost its link;
- false: manual CLEANING and OTHER, a generated WEANING, the WEIGHING round
  (it keeps its own weights-evidence refusal) and every other category;
- every true duty still answers a bare complete with 409.
"""

from datetime import date, timedelta
from typing import Any

import httpx
import pytest

from app.api import _shared
from app.api import tasks as tasks_api
from app.api._shared import task_action_url, task_requires_form
from app.db import get_sessionmaker
from app.models import Farm, Task, TaskCategory
from app.permissions import TASK_CATEGORY_ACTION_PERMISSIONS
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
from .type_helpers import JsonObject, json_object, json_objects

LINKED_FORM_DETAIL = "Use the linked form to complete this duty"

FORM_CATEGORIES = frozenset({"VACCINE", "DEWORMING", "ULTRASOUND", "KIDDING_DUE"})


def expected_requires_form(category: str, *, auto_generated: bool, linked: bool) -> bool:
    """The rule as the plan states it, not as the code computes it. ``linked``
    is the record a scan or kidding form opens (the breeding record)."""
    if category in ("VACCINE", "DEWORMING"):
        return True
    if category in ("ULTRASOUND", "KIDDING_DUE"):
        return linked or auto_generated
    return False


@pytest.mark.parametrize("auto_generated", [True, False])
@pytest.mark.parametrize("linked", [True, False])
@pytest.mark.parametrize("category", [category.value for category in TaskCategory])
def test_requires_form_follows_the_rule_for_every_category(
    category: str, linked: bool, auto_generated: bool
) -> None:
    """Every category, linked or not, generated or manual."""
    task = Task(
        farm_id=1,
        title="probe",
        due_date=today(),
        category=category,
        auto_generated=auto_generated,
        animal_id=1 if linked else None,
        purchase_batch_id=1 if linked else None,
        breeding_record_id=1 if linked else None,
    )
    task.id = 41
    assert task_requires_form(task) is expected_requires_form(
        category, auto_generated=auto_generated, linked=linked
    )
    # A form link always means the form is required: the board's fallback
    # for an answer without the flag (an older server) is the link itself.
    if task_action_url(task) is not None:
        assert task_requires_form(task)


def test_every_form_category_declares_the_permission_its_form_needs() -> None:
    """A duty that closes only through its form lands on a role that can
    submit that form: the tablet offers no Done for it."""
    for category in FORM_CATEGORIES:
        assert TASK_CATEGORY_ACTION_PERMISSIONS[category], category


def test_the_route_and_the_flag_import_one_predicate() -> None:
    """No second copy of the rule in the router (it used to keep its own
    category set beside _shared.task_action_url)."""
    assert vars(tasks_api)["task_requires_form"] is _shared.task_requires_form
    assert "FORM_LINKED_TASK_CATEGORIES" not in vars(tasks_api)


async def test_the_complete_route_refuses_by_the_flags_predicate(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever task_requires_form says is what the route enforces and what
    task_out publishes: both read the one function."""
    owner = await owner_with_farm(client)
    duty = await make_duty(client, owner, "Fix the gate", category="OTHER")
    assert duty["requires_form"] is False
    seen: list[int] = []

    def flagged(task: Task) -> bool:
        seen.append(task.id)
        return True

    monkeypatch.setattr(tasks_api, "task_requires_form", flagged)
    monkeypatch.setattr(_shared, "task_requires_form", flagged)
    read = await client.get(f"/api/tasks/{duty['id']}", headers=owner)
    assert read.status_code == 200, read.text
    assert read.json()["requires_form"] is True
    resp = await complete_duty(client, owner, duty["id"])
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == LINKED_FORM_DETAIL
    assert duty["id"] in seen


async def _issue_herd_rounds(monkeypatch: pytest.MonkeyPatch, farm_id: int) -> None:
    """Herd rounds of both form categories: run the sweep on 12 June of next
    year, after the farm was created, for the June herd deworming round and
    the herd's first PPR vaccination round (with the late March FMD and May
    ET + HS rounds). cadence-jan27 re-baseline: this used the January CCPP
    and deworming rounds, which the calendar no longer has (register
    CAL-CCPP and Q8)."""
    frozen = date(today().year + 1, 6, 12)

    def frozen_today(timezone_name: str) -> date:
        assert timezone_name == "Asia/Kolkata"
        return frozen

    with monkeypatch.context() as patch:
        patch.setattr("app.services.cadence.today", frozen_today)
        async with get_sessionmaker()() as db:
            farm = await db.get(Farm, farm_id)
            assert farm is not None
            await ensure_cadence_tasks(db, farm)
            await db.commit()


async def _insert_unlinked_generated_duty(farm_id: int, category: str, title: str) -> int:
    """A generated form duty that lost its link (legacy or out-of-process
    damage: the generators always write the link)."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            due_date=today() - timedelta(days=2),
            category=category,
            auto_generated=True,
        )
        db.add(task)
        await db.commit()
        return int(task.id)


async def _pregnancy(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    doe_tag: str,
    buck_tag: str,
    breeding_date: date,
) -> tuple[JsonObject, JsonObject]:
    doe = await make_doe(client, owner, tag=doe_tag)
    buck = await make_buck(client, owner, tag=buck_tag)
    br = await make_breeding(client, owner, doe, buck, breeding_date)
    return doe, await submit_ultrasound(client, owner, br["id"], pregnant=True)


async def test_the_board_flags_every_form_duty_and_its_bare_complete_still_409s(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])

    # A doe-scoped pre-kidding ET + TT (VACCINE, one animal) and her linked
    # KIDDING_DUE.
    doe, carrying = await _pregnancy(client, owner, "D-501", "B-501", today() - timedelta(days=120))
    # A pending pregnancy check (ULTRASOUND, linked).
    open_doe = await make_doe(client, owner, tag="D-502")
    open_buck = await make_buck(client, owner, tag="B-502")
    scan = await make_breeding(client, owner, open_doe, open_buck, today() - timedelta(days=40))
    # A kidding, for its generated WEANING duty.
    _dam, kidded = await _pregnancy(client, owner, "D-503", "B-503", today() - timedelta(days=160))
    await record_kidding(
        client,
        owner,
        kidded,
        date.fromisoformat(kidded["expected_kidding_date"]),
        [{"tag": "K-503", "sex": "F", "birth_weight": 2.6, "status": "ALIVE"}],
    )
    # A purchase batch's quarantine doses (VACCINE and DEWORMING, batch).
    batch_id = await make_batch(client, owner, today() - timedelta(days=10))
    # Herd rounds (VACCINE and DEWORMING, no animal or batch) and the monthly
    # WEIGHING round.
    await _issue_herd_rounds(monkeypatch, farm_id)
    # A generated KIDDING_DUE and a generated ULTRASOUND with no link.
    unlinked_kidding = await _insert_unlinked_generated_duty(farm_id, "KIDDING_DUE", "Kidding due")
    unlinked_scan = await _insert_unlinked_generated_duty(farm_id, "ULTRASOUND", "Pregnancy check")
    # Manual duties.
    cleaning = await make_duty(client, owner, "Scrub the kidding pen", category="CLEANING")
    other = await make_duty(client, owner, "Fix the gate", category="OTHER")

    rows = all_tasks(await get_tabs(client, owner))
    by_id = {row["id"]: row for row in rows}

    def pick(**match: Any) -> JsonObject:
        found = [row for row in rows if all(row[key] == value for key, value in match.items())]
        assert found, match
        return found[0]

    must_require = {
        "animal VACCINE": pick(category="VACCINE", animal_id=doe["id"], status="PENDING"),
        "batch VACCINE": pick(category="VACCINE", purchase_batch_id=batch_id),
        "batch DEWORMING": pick(category="DEWORMING", purchase_batch_id=batch_id),
        "herd VACCINE round": pick(
            category="VACCINE",
            animal_id=None,
            purchase_batch_id=None,
            title_key="ppr_vaccination_round",
        ),
        "herd DEWORMING round": pick(
            category="DEWORMING",
            animal_id=None,
            purchase_batch_id=None,
            title_key="deworming_round",
        ),
        "linked ULTRASOUND": pick(category="ULTRASOUND", breeding_record_id=scan["id"]),
        "linked KIDDING_DUE": pick(category="KIDDING_DUE", breeding_record_id=carrying["id"]),
        "unlinked generated KIDDING_DUE": by_id[unlinked_kidding],
        "unlinked generated ULTRASOUND": by_id[unlinked_scan],
    }
    must_not_require = {
        "manual CLEANING": by_id[cleaning["id"]],
        "manual OTHER": by_id[other["id"]],
        "generated WEANING": pick(category="WEANING", breeding_record_id=kidded["id"]),
        "WEIGHING round": pick(category="WEIGHING", title_key="monthly_weighing_round"),
    }
    for name, row in must_require.items():
        assert row["requires_form"] is True, name
        assert row["status"] == "PENDING", name
    for name, row in must_not_require.items():
        assert row["requires_form"] is False, name
    assert must_require["unlinked generated KIDDING_DUE"]["action_url"] is None
    assert must_require["herd VACCINE round"]["action_url"] is not None

    # Every row the board shows carries the flag, by the rule.
    for row in rows:
        assert row["requires_form"] is expected_requires_form(
            row["category"],
            auto_generated=row["auto_generated"],
            linked=row["breeding_record_id"] is not None,
        ), row

    # The flag is the complete route's own fence: a bare complete still 409s,
    # and the duty stays open for its form.
    for name, row in must_require.items():
        resp = await complete_duty(client, owner, row["id"])
        assert resp.status_code == 409, (name, resp.text)
        assert resp.json()["detail"] == LINKED_FORM_DETAIL, name
    after = {row["id"]: row for row in all_tasks(await get_tabs(client, owner))}
    for name, row in must_require.items():
        assert after[row["id"]]["status"] == "PENDING", name
    # A duty without the flag is not refused as a form duty.
    done = await complete_duty(client, owner, other["id"])
    assert done.status_code == 200, done.text
    assert done.json()["requires_form"] is False


async def test_the_vets_tablet_board_and_single_reads_carry_the_flag(
    client: httpx.AsyncClient,
) -> None:
    """The tablet reads its board with view=worker; the single-duty read and
    a skip's answer carry the flag too."""
    owner = await owner_with_farm(client)
    vet, _vet_id = await worker_headers(client, owner, "VET", "vet@farm.in")
    open_doe = await make_doe(client, owner, tag="D-601")
    open_buck = await make_buck(client, owner, tag="B-601")
    await make_breeding(client, owner, open_doe, open_buck, today() - timedelta(days=40))
    _doe, carrying = await _pregnancy(
        client, owner, "D-602", "B-602", today() - timedelta(days=120)
    )

    resp = await client.get("/api/tasks", params={"view": "worker"}, headers=vet)
    assert resp.status_code == 200, resp.text
    board = json_object(resp.json())
    tablet_rows = json_objects(board["overdue"]) + json_objects(board["today"])
    form_rows = [row for row in tablet_rows if row["category"] in FORM_CATEGORIES]
    assert {row["category"] for row in form_rows} >= {"ULTRASOUND", "VACCINE"}, tablet_rows
    for row in tablet_rows:
        assert row["requires_form"] is (row["category"] in FORM_CATEGORIES), row

    kidding = next(
        row
        for row in all_tasks(await get_tabs(client, owner))
        if row["category"] == "KIDDING_DUE" and row["breeding_record_id"] == carrying["id"]
    )
    single = await client.get(f"/api/tasks/{kidding['id']}", headers=owner)
    assert single.status_code == 200, single.text
    assert single.json()["requires_form"] is True
    # The manager board's typed-reason skip stays open for a form duty, and
    # its answer still says what kind of duty it was.
    skipped = await client.post(
        f"/api/tasks/{kidding['id']}/skip",
        json={"reason": "Sold before kidding was expected"},
        headers=owner,
    )
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["status"] == "SKIPPED"
    assert skipped.json()["requires_form"] is True
