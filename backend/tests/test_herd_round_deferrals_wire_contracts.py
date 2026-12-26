"""herd-round-deferrals-and-spacing, verification round 5 (convergence): the
server's side of the wire audit.

Round 5 found the Not-fit panel's Void calling POST
/api/health/fitness-marks/{id}/void, which depends on RequiredIdempotencyKey
and refuses a keyless request (422) before any work, while the published
contract called the key optional and the app never sent one. The fix
publishes the key as required (app/main.py), the frontend transport sends it
(isIdempotencyProtectedMutation), and tests/test_contract_drift.py now holds
the published required set equal to the routes that refuse a keyless request.
These tests pin what the server takes from the app's two mark writes and from
the tablet's outbox on the duties this cluster adds:

- the mark void: a keyless request is refused and changes nothing; a keyed
  one voids, and its retry under the same key replays the first answer;
- the mark: the transport sends the key the route accepts, so a lost answer
  is replayed with its vet-review ids (a keyless re-send is a same-day
  no-op that reports none);
- the vet's fitness review closes with the tablet's saved bodies (Done:
  performed_at; Skip: the reason too) under the action's key, while a
  vaccine list refuses a bare completion and says it needs its form.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import func, select

from app.db import get_sessionmaker
from app.models import Farm, Task, VaccineFitnessMark
from app.schemas.health import FITNESS_MARK_ALREADY_VOIDED_DETAIL
from app.services.health import VACCINE_FITNESS_VET_REVIEW_KEY
from app.utils import today

from .herd_round_deferrals_helpers import animal, farm, marks_of
from .test_hfu_02_release_rounds import herd_round
from .type_helpers import Headers, json_int

MARKS = "/api/health/fitness-marks"
# tests/conftest.py's normalised name for the void in the auto-key hook.
VOID_HOOK_PATH = "/api/health/fitness-marks-void"
KEY_REUSED_DETAIL = "Idempotency-Key was already used with a different request"
PPR_TITLE = "PPR annual vaccination round (test) — listed animals only"


def farm_today() -> date:
    return today("Asia/Kolkata")


def keyed(headers: Headers, key: str) -> Headers:
    return headers | {"Idempotency-Key": key}


async def second_failure(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, goat: int, *, key: str | None = None
) -> tuple[int, httpx.Response]:
    """Her second 'Not fit today' since her last PPR dose (S-VET-REVIEW's
    setup): an eyelid mark two weeks ago, then one today on the herd's PPR
    round, which asks the vet to look at her. The caller keeps another goat
    on the round, so it stays open. Returns the round's id and the second
    mark's answer."""
    async with get_sessionmaker()() as db:
        owner = await db.get(Farm, farm_id)
        assert owner is not None
        db.add(
            VaccineFitnessMark(
                farm_id=farm_id,
                animal_id=goat,
                task_id=None,
                marked_on=farm_today() - timedelta(days=14),
                signs=["FAMACHA_4_5"],
                recorded_by_id=owner.owner_id,
            )
        )
        await db.commit()
    ppr = await herd_round(
        farm_id, title_key="ppr_vaccination_round", title=PPR_TITLE, snapshot_day=farm_today()
    )
    body = {"task_id": ppr, "animal_ids": [goat], "signs": ["FAMACHA_4_5"]}
    answer = await client.post(
        MARKS, json=body, headers=keyed(headers, key) if key is not None else headers
    )
    assert answer.status_code == 200, answer.text
    return ppr, answer


async def test_r5_a_mark_void_needs_its_key_and_a_retry_with_it_replays(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R29 through the route the Not-fit panel calls. A void with no
    Idempotency-Key is refused 422 before any work and the mark stays; with a
    key it voids once, and a retry with the same key and body (a lost answer)
    replays the first answer byte for byte. The same key with another reason
    is refused, and a fresh key finds the mark already voided.

    matrix: HRDS-R5-MARK-VOID-KEY
    """
    headers, _farm_id = await farm(client)
    goat = await animal(client, headers, "R5-VOID-1")
    stored = await client.post(
        MARKS,
        json={"animal_ids": [goat], "signs": ["FEVER"], "temperature_c": 40.4},
        headers=headers,
    )
    assert stored.status_code == 200, stored.text
    mark_id = json_int(stored.json()["marks"][0]["id"])
    url = f"{MARKS}/{mark_id}/void"
    # A genuinely keyless request: the test client's auto-key hook covers the
    # void (tests/conftest.py mirrors the spec's required set).
    from tests import conftest

    monkeypatch.setattr(
        conftest,
        "IDEMPOTENCY_REQUIRED_PATHS",
        conftest.IDEMPOTENCY_REQUIRED_PATHS - {VOID_HOOK_PATH},
    )
    keyless = await client.post(url, json={"reason": "Marked the wrong goat"}, headers=headers)
    assert keyless.status_code == 422, keyless.text
    assert "Idempotency-Key header is required" in keyless.text
    (untouched,) = await marks_of(goat)
    assert untouched.voided_at is None
    key = f"void-{uuid4()}"
    first = await client.post(
        url, json={"reason": "Marked the wrong goat"}, headers=keyed(headers, key)
    )
    assert first.status_code == 200, first.text
    assert first.json()["can_void"] is False and first.json()["voided_at"] is not None
    retried = await client.post(
        url, json={"reason": "Marked the wrong goat"}, headers=keyed(headers, key)
    )
    assert retried.status_code == 200, retried.text
    assert retried.json() == first.json()
    reused = await client.post(url, json={"reason": "Another reason"}, headers=keyed(headers, key))
    assert reused.status_code == 409, reused.text
    assert reused.json()["detail"] == KEY_REUSED_DETAIL
    fresh = await client.post(
        url, json={"reason": "Marked the wrong goat"}, headers=keyed(headers, f"void-{uuid4()}")
    )
    assert fresh.status_code == 409, fresh.text
    assert fresh.json()["detail"] == FITNESS_MARK_ALREADY_VOIDED_DETAIL
    (voided,) = await marks_of(goat)
    assert voided.voided_at is not None and voided.void_reason == "Marked the wrong goat"


async def test_r5_a_marks_key_replays_its_answer_with_the_vets_review(
    client: httpx.AsyncClient,
) -> None:
    """The mark route accepts the Idempotency-Key, and the transport now
    sends it (isIdempotencyProtectedMutation): a second failure's mark asks
    the vet (one review duty), and its retry under the same key (the crew's
    tablet lost the answer) replays that answer with the review's id, so the
    'vet asked' line still shows. A keyless re-send of the same mark is a
    same-day no-op: nothing more is stored and no review is reported. The
    same key with other signs is refused and stores nothing.

    matrix: HRDS-R5-MARK-KEY
    """
    headers, farm_id = await farm(client)
    goat = await animal(client, headers, "R5-MARK-1")
    await animal(client, headers, "R5-MARK-STILL-ASKED")
    key = f"mark-{uuid4()}"
    ppr, second = await second_failure(client, headers, farm_id, goat, key=key)
    (review_id,) = second.json()["vet_review_task_ids"]
    body = {"task_id": ppr, "animal_ids": [goat], "signs": ["FAMACHA_4_5"]}
    replayed = await client.post(MARKS, json=body, headers=keyed(headers, key))
    assert replayed.status_code == 200, replayed.text
    assert replayed.json() == second.json()
    keyless = await client.post(MARKS, json=body, headers=headers)
    assert keyless.status_code == 200, keyless.text
    assert keyless.json()["vet_review_task_ids"] == []
    reused = await client.post(
        MARKS, json={**body, "signs": ["BOTTLE_JAW"]}, headers=keyed(headers, key)
    )
    assert reused.status_code == 409, reused.text
    assert reused.json()["detail"] == KEY_REUSED_DETAIL
    async with get_sessionmaker()() as db:
        today_marks = (
            await db.execute(
                select(func.count())
                .select_from(VaccineFitnessMark)
                .where(
                    VaccineFitnessMark.animal_id == goat,
                    VaccineFitnessMark.marked_on == farm_today(),
                )
            )
        ).scalar_one()
        reviews = (
            await db.execute(
                select(func.count())
                .select_from(Task)
                .where(Task.animal_id == goat, Task.title_key == VACCINE_FITNESS_VET_REVIEW_KEY)
            )
        ).scalar_one()
    assert (today_marks, reviews) == (1, 1)
    assert review_id > 0


async def test_r5_the_tablet_closes_the_vets_review_with_its_saved_bodies(
    client: httpx.AsyncClient,
) -> None:
    """The shed tablet closes the duties this cluster adds through its
    outbox: each Done or Skip is saved before the first request and sent
    with that body and one Idempotency-Key (src/lib/worker-outbox.ts
    workerActionBody). The vet's fitness review is a health check the board
    offers Done and Skip on (requires_form false, with the 'Record a
    treatment' link to her record): its Done with {performed_at} closes it,
    and the retry with the same key replays; a second goat's review is
    skipped with the tablet's reason. A vaccine list (here the herd's PPR
    round) says it needs its form, and a bare completion is refused, so the
    tablet never offers one.

    matrix: HRDS-R5-TABLET-VET-REVIEW
    """
    headers, farm_id = await farm(client)
    goats = [await animal(client, headers, f"R5-TAB-{index}") for index in range(2)]
    await animal(client, headers, "R5-TAB-STILL-ASKED")
    ppr, first = await second_failure(client, headers, farm_id, goats[0])
    (done_review,) = first.json()["vet_review_task_ids"]
    async with get_sessionmaker()() as db:
        owner = await db.get(Farm, farm_id)
        assert owner is not None
        db.add(
            VaccineFitnessMark(
                farm_id=farm_id,
                animal_id=goats[1],
                task_id=None,
                marked_on=farm_today() - timedelta(days=14),
                signs=["FAMACHA_4_5"],
                recorded_by_id=owner.owner_id,
            )
        )
        await db.commit()
    other = await client.post(
        MARKS,
        json={"task_id": ppr, "animal_ids": [goats[1]], "signs": ["FAMACHA_4_5"]},
        headers=headers,
    )
    assert other.status_code == 200, other.text
    (skip_review,) = other.json()["vet_review_task_ids"]
    board = await client.get("/api/tasks", headers=headers)
    assert board.status_code == 200, board.text
    cards = {
        task["id"]: task
        for bucket in ("today", "overdue", "upcoming")
        for task in board.json()[bucket]
    }
    assert cards[done_review]["requires_form"] is False
    assert f"animal_id={goats[0]}" in (cards[done_review]["treatment_record_url"] or "")
    assert cards[ppr]["requires_form"] is True
    bare = await client.post(
        f"/api/tasks/{ppr}/complete",
        json={"performed_at": datetime.now(UTC).isoformat()},
        headers=keyed(headers, f"done-{uuid4()}"),
    )
    assert bare.status_code == 409, bare.text
    tapped = datetime.now(UTC).replace(microsecond=0).isoformat()
    key = f"done-{uuid4()}"
    done = await client.post(
        f"/api/tasks/{done_review}/complete",
        json={"performed_at": tapped},
        headers=keyed(headers, key),
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "DONE"
    retried = await client.post(
        f"/api/tasks/{done_review}/complete",
        json={"performed_at": tapped},
        headers=keyed(headers, key),
    )
    assert retried.status_code == 200, retried.text
    assert retried.json() == done.json()
    skipped = await client.post(
        f"/api/tasks/{skip_review}/skip",
        json={"reason": "Vet not on the farm today", "performed_at": tapped},
        headers=keyed(headers, f"skip-{uuid4()}"),
    )
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["status"] == "SKIPPED"
    assert skipped.json()["skip_reason"] == "Vet not on the farm today"
