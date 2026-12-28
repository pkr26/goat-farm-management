"""hfu-09: a wrong health record is voided, never edited or deleted.

Before hfu-09 the health log had no void or correct route, and every reader
treated every row as a real dose or a real medicine hold:

1. a PPR dose recorded for a goat the worker was excluding (Enter in the old
   reason box) kept the goat covered in the round, and no round asked again;
2. a pen entered twice gave every goat two same-day FMD doses, so the kids'
   booster round (exactly one valid dose) never listed them;
3. a withdrawal treatment recorded on the wrong pen held healthy males from
   sale for good;
4. a mistyped back-dated dose from the go-live checklist could never be fixed;
5. the expense booked with an entry could not be reversed either.

POST /api/health/events/{event_id}/void now stamps the record (or its whole
submission) voided with a reason. Every dose, withdrawal and chronology
reader ignores voided rows; an open round asks again (or re-points its
coverage at a same-day twin); a dose a goat now owes and no duty asks goes on
a catch-up round, decided and credited by one rule
(services/health_rounds.catch_up_pair_standing); every other gap is reported
with its reason. The lists keep the voided rows, struck through.

Test ids in the docstrings are the approved plan's matrix (V, R, M, C).
"""

from __future__ import annotations

from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.api.health import QUARANTINE_PEN_VACCINE_DETAIL
from app.db import get_engine, get_sessionmaker
from app.models import (
    Farm,
    HealthEvent,
    HealthRound,
    HealthRoundTarget,
    Task,
    Transaction,
)
from app.services.cadence import CADENCE_HERD_ROUND_KEYS
from app.services.health_rounds import (
    _RELEASE_IGNORES_ROUND_KEYS,
    earliest_reaching_dose_day,
    reach_threshold,
    round_counts,
)
from app.services.tasks import complete_task
from app.utils import add_months, today

from .conftest import BACKEND_DIR, owner_with_farm
from .herd_round_deferrals_helpers import post_vaccine_answering
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_cadence import (
    age_farm_creation,
    farm_tasks,
    freeze_business_date,
    purchase_batch,
    run_ensure,
)
from .test_feeding_extended import worker_headers
from .test_hfu_02_release_rounds import (
    ET_HS_TITLE,
    PPR_TITLE,
    batch_animals,
    coverage,
    dose,
    dose_through_round,
    herd_round,
    ist_morning,
    task_row,
)
from .test_young_stock_course import (
    BOOSTER,
    FOUR_MONTH,
    components_of,
    farm_with_kids,
    first_dose_rounds,
    make_kid,
    seed_dose,
    young_stock_rounds,
)
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

CATCH_UP_KEY = "health_record_void_catch_up_round"
ALREADY_VOIDED = "Health record is already voided"
OWNER_ONLY = "Only the farm owner can void this health record"
WITHDRAWAL_ACK = "Voiding this record lifts a medicine withdrawal; confirm it to continue"
ENTRY_UNAVAILABLE = "This record cannot be voided as a whole entry; void each animal's record"
ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
HS = "Haemorrhagic Septicaemia (HS)"
ET_TT = "Enterotoxaemia (ET) + Tetanus (TT)"
PRE_KIDDING = "ET + TT pre-kidding"
GOAT_POX_TITLE = "Goat Pox round ({year})"
FMD_ROUND_TITLE = "FMD vaccination round ({year}) — listed animals only"
SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parent.parent.parent
    / "frontend"
    / "src"
    / "lib"
    / "server-error-phrases.ts"
)
MIGRATION_FILE = "f1a3c5e7b9d2_health_event_void.py"
REVISION = "f1a3c5e7b9d2"
PARENT = "d7f9b1c3e5a8"


def farm_today() -> date:
    return today("Asia/Kolkata")


def ago(days: int) -> date:
    return farm_today() - timedelta(days=days)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
# herd-round-deferrals-and-spacing re-baseline: a doe kept in another pen to
# hold a round open stands in RESTING, not BREEDING. A female in the breeding
# pen may be in kid, and the one deferral rule leaves her off PPR and goat pox
# (register Q17, CAL-GOAT-POX), which would settle her unit and close the
# round she is there to keep open.
async def adult(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    *,
    bucket: str = "FOUNDATION",
    sex: str = "F",
    age_days: int = 900,
) -> int:
    payload: dict[str, Any] = {
        "tag_number": tag,
        "sex": sex,
        "source": "PURCHASED",
        "current_bucket": bucket,
        "estimated_dob": ago(age_days).isoformat(),
        "historical_import_reason": "Void test fixture",
    }
    if bucket == "BREEDING":
        payload["weight_kg"] = 30.0
    resp = await client.post("/api/animals", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return json_int(resp.json()["id"])


async def void(
    client: httpx.AsyncClient,
    headers: Headers,
    event_id: int,
    *,
    reason: object = "Recorded for the wrong goat",
    scope: str | None = None,
    ask_again: bool | None = None,
    lift: bool | None = None,
    key: str | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {"reason": reason}
    if scope is not None:
        body["scope"] = scope
    if ask_again is not None:
        body["ask_again"] = ask_again
    if lift is not None:
        body["lift_withdrawal_acknowledged"] = lift
    extra = {"Idempotency-Key": key} if key is not None else {}
    return await client.post(
        f"/api/health/events/{event_id}/void", json=body, headers=headers | extra
    )


async def voided_ok(
    client: httpx.AsyncClient, headers: Headers, event_id: int, **kwargs: Any
) -> JsonObject:
    response = await void(client, headers, event_id, **kwargs)
    assert response.status_code == 200, response.text
    return json_object(response.json())


async def preview(
    client: httpx.AsyncClient, headers: Headers, event_id: int, scope: str = "event"
) -> httpx.Response:
    return await client.post(
        f"/api/health/events/{event_id}/void-preview", json={"scope": scope}, headers=headers
    )


async def record(
    client: httpx.AsyncClient, headers: Headers, payload: dict[str, Any]
) -> list[JsonObject]:
    response = await client.post("/api/health/events", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return json_objects(response.json())


async def vaccine(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    on: date,
    *,
    target: str,
    template: str | None = None,
    product: str = "Field vial",
    # Any: callers spread a **dict of record fields alongside it.
    given_anyway: Any = None,
    **extra: Any,
) -> int:
    """One goat's VACCINE record, linked to ``template`` or to none.

    herd-round-deferrals-and-spacing repair 1 (RI9): a deferral refusal is
    answered only at a call that documents the goat and its reason
    (``given_anyway``: the camp's or the vet's dose, given anyway); any
    other refusal fails the test. A seller's dose (given_before_purchase)
    is never checked."""
    payload: dict[str, Any] = {
        "scope": "animal",
        "animal_id": animal_id,
        "type": "VACCINE",
        "disease_target": target,
        "product_name": product,
        "date": on.isoformat(),
        "et_repeat_acknowledged": True,
    } | extra
    if template is not None:
        payload["schedule_template_name"] = template
    if payload.get("given_before_purchase") or "vaccine_deferral_given_ids" in payload:
        (event,) = await record(client, headers, payload)
        return json_int(event["id"])
    response = await post_vaccine_answering(
        client, headers, payload, given_anyway=given_anyway or {}
    )
    assert response.status_code == 201, response.text
    (event,) = json_objects(response.json())
    return json_int(event["id"])


async def record_pen(
    client: httpx.AsyncClient,
    headers: Headers,
    bucket: str,
    *,
    # Any: callers spread a **dict of record fields alongside it.
    given_anyway: Any = None,
    **fields: Any,
) -> list[JsonObject]:
    """One reviewed pen submission (a bucket-scoped entry). herd-round-
    deferrals-and-spacing repair 1 (RI9): a vaccine pen entry answers a
    deferral refusal only for the goats and reasons its call documents
    (``given_anyway``); any other refusal fails the test."""
    previewed = await client.post(
        "/api/health/events/preview", json={"scope": "bucket", "bucket": bucket}, headers=headers
    )
    assert previewed.status_code == 200, previewed.text
    reviewed = previewed.json()["target_animal_ids"]
    body = {"scope": "bucket", "bucket": bucket, "expected_animal_ids": reviewed} | fields
    if fields.get("type") != "VACCINE":
        return await record(client, headers, body)
    response = await post_vaccine_answering(client, headers, body, given_anyway=given_anyway or {})
    assert response.status_code == 201, response.text
    return json_objects(response.json())


async def event_column(event_id: int, column: str) -> Any:
    async with get_sessionmaker()() as db:
        return (
            await db.execute(
                text(f"SELECT {column} FROM health_events WHERE id = :id"), {"id": event_id}
            )
        ).scalar_one()


async def progress(client: httpx.AsyncClient, headers: Headers, task_id: int) -> JsonObject:
    read = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert read.status_code == 200, read.text
    return json_object(read.json())


async def catch_up_rounds(farm_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.farm_id == farm_id, Task.title_key == CATCH_UP_KEY)
                    .order_by(Task.id)
                )
            ).scalars()
        )


async def round_targets(task_id: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(HealthRoundTarget.animal_id)
                    .where(HealthRoundTarget.task_id == task_id)
                    .order_by(HealthRoundTarget.animal_id)
                )
            ).scalars()
        )


async def required_components(task_id: int) -> list[str]:
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, task_id)
        assert round_ is not None
        return list(round_.required_components)


async def remaining_units(task_id: int) -> int:
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, task_id)
        assert round_ is not None
        return (await round_counts(db, round_))[3]


async def health_transactions(farm_id: int) -> list[dict[str, Any]]:
    async with get_sessionmaker()() as db:
        rows = await db.execute(
            text(
                "SELECT id, amount, source_id, correction_of_id, voided_at, void_reason, notes, "
                "related_animal_id FROM transactions WHERE farm_id = :f "
                "AND source_type = 'HEALTH_EVENT' ORDER BY id"
            ),
            {"f": farm_id},
        )
        return [dict(row._mapping) for row in rows]


async def backdate_entry(event_ids: list[int], days: int) -> None:
    """The farm day moves on: the record was entered ``days`` ago."""
    async with get_sessionmaker()() as db:
        await db.execute(
            text(
                "UPDATE health_events SET created_at = created_at - make_interval(days => :d) "
                "WHERE id = ANY(:ids)"
            ),
            {"d": days, "ids": event_ids},
        )
        await db.commit()


async def schedule_row(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, name: str
) -> JsonObject:
    read = await client.get(f"/api/health/schedule/{animal_id}", headers=headers)
    assert read.status_code == 200, read.text
    return next(row for row in read.json()["rows"] if row["template_name"] == name)


async def declared_round(
    farm_id: int,
    *,
    title: str,
    title_key: str,
    on: date,
    title_args: dict[str, object] | None = None,
) -> int:
    """A herd round snapshotted (and declared, farm time) on ``on``."""
    return await herd_round(
        farm_id,
        title_key=title_key,
        title=title,
        snapshot_day=on,
        snapshot_at=ist_morning(on),
        title_args=title_args,
    )


async def close_round(task_id: int) -> None:
    """The crew finished the round: DONE, as the duty board closes it."""
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        await complete_task(db, task, None)
        await db.commit()


def catch_up_sets(body: JsonObject) -> list[tuple[list[str], list[str], list[int]]]:
    return [
        (list(row["components"]), list(row["herd_components"]), list(row["animal_ids"]))
        for row in body["catch_ups"]
    ]


def unasked_lines(body: JsonObject, key: str = "unasked") -> list[tuple[int, str, str]]:
    return [(json_int(row["animal_id"]), row["component"], row["reason"]) for row in body[key]]


def assert_never_silent(
    body: JsonObject,
    evidenced: set[tuple[int, str]],
    quiet: set[tuple[int, str]] = frozenset(),  # type: ignore[assignment]
) -> None:
    """V19: every evidenced (animal, programme or label) pair has exactly one
    outcome: on exactly one catch-up, in exactly one unasked line, or one the
    test names as quiet (a twin covers it, a duty asks it, or it is not
    owed). Nothing else is reported."""
    listed: list[tuple[int, str]] = [
        (json_int(animal), component)
        for row in body["catch_ups"]
        for component in row["components"]
        for animal in row["animal_ids"]
    ]
    lines = [(json_int(row["animal_id"]), row["component"]) for row in body["unasked"]]
    for pair in evidenced:
        outcomes = listed.count(pair) + lines.count(pair) + (1 if pair in quiet else 0)
        assert outcomes == 1, (pair, listed, lines, quiet)
    assert set(listed) | set(lines) <= evidenced, (listed, lines, evidenced)


async def open_ppr_round(
    client: httpx.AsyncClient, headers: Headers
) -> tuple[int, int, int, int, int]:
    """A PENDING PPR round over two adults in two pens; the FOUNDATION adult
    is dosed through the round (event E). Returns farm, task, a1, a2, E."""
    farm_id = int(headers["X-Farm-Id"])
    a1 = await adult(client, headers, "PPR-1")
    a2 = await adult(client, headers, "PPR-2", bucket="RESTING")
    day0 = ago(5)
    task_id = await herd_round(
        farm_id, title_key="ppr_vaccination_round", title=PPR_TITLE, snapshot_day=day0
    )
    dosed = await dose_through_round(client, headers, task_id, "PPR", day0)
    assert dosed.status_code == 201, dosed.text
    (event,) = json_objects(dosed.json())
    return farm_id, task_id, a1, a2, json_int(event["id"])


# ---------------------------------------------------------------------------
# Open rounds: an open round asks again, a twin keeps covering
# ---------------------------------------------------------------------------
async def test_v01_voiding_a_covering_dose_uncovers_the_target_and_the_log_keeps_it(
    client: httpx.AsyncClient,
) -> None:
    """V01 (spec 1)."""
    owner = await owner_with_farm(client)
    _farm, task_id, a1, _a2, event_id = await open_ppr_round(client, owner)
    assert (await progress(client, owner, task_id))["remaining_units"] == 1

    body = await voided_ok(client, owner, event_id, reason="  Goat was being excluded  ")
    assert [json_int(row["id"]) for row in body["voided"]] == [event_id]
    assert body["voided"][0]["void_reason"] == "Goat was being excluded"
    # The open round asks again itself: no catch-up duty, nothing unasked.
    assert body["catch_ups"] == [] and body["catch_up_task_id"] is None
    assert body["unasked"] == []
    assert body["ledger_adjusted"] is False
    assert_never_silent(body, {(a1, "PPR")}, quiet={(a1, "PPR")})

    after = await progress(client, owner, task_id)
    assert after["remaining_units"] == 2
    assert after["task_status"] == "PENDING"
    target = next(row for row in after["targets"] if row["animal_id"] == a1)
    assert target["covered_components"] == []
    assert await coverage(task_id) == {}

    # The log keeps the record, marked voided, and still counts it.
    listed = await client.get("/api/health/events", headers=owner)
    assert listed.json()["total"] == 1
    (row,) = listed.json()["events"]
    assert row["id"] == event_id
    assert row["voided_at"] is not None
    assert row["void_reason"] == "Goat was being excluded"
    assert row["voided_by_id"] is not None
    assert row["entry_id"] == event_id
    assert row["created_by_id"] == row["voided_by_id"]
    # So does the animal's profile.
    profile = await client.get(f"/api/animals/{a1}", headers=owner)
    assert profile.status_code == 200, profile.text
    assert profile.json()["health_events_total"] == 1
    assert profile.json()["health_events"][0]["voided_at"] is not None


async def test_v02a_voiding_one_of_two_same_day_doses_repoints_coverage_to_its_twin(
    client: httpx.AsyncClient,
) -> None:
    """V02 (a), spec 2: the duplicate's twin still covers."""
    owner = await owner_with_farm(client)
    _farm, task_id, a1, _a2, event_id = await open_ppr_round(client, owner)
    twin = await dose(client, owner, a1, "PPR", ago(5))
    assert (await coverage(task_id))[(a1, "PPR")] == event_id

    body = await voided_ok(client, owner, event_id)
    assert (await coverage(task_id))[(a1, "PPR")] == twin
    assert (await progress(client, owner, task_id))["remaining_units"] == 1
    assert body["catch_ups"] == [] and body["unasked"] == []


FMD_TITLE_ARGS = {"year": 2026, "month": "September"}


async def test_v02b_an_unlinked_same_day_twin_recovers_an_open_round(
    client: httpx.AsyncClient,
) -> None:
    """V02 (b), critique #2: the round-linked FMD record W is voided while an
    unlinked 'FMD + HS' record U of another product stands for the same goat
    on the same day. The round is covered by U, asks nothing, reports nothing."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "TWIN-U")
    # A second goat in another pen keeps the round open.
    await adult(client, owner, "TWIN-U-2", bucket="RESTING")
    await dose(client, owner, goat, "FMD", ago(200))
    day0 = ago(5)
    task_id = await declared_round(
        farm_id,
        title=FMD_ROUND_TITLE,
        title_key="fmd_vaccination_round",
        on=day0,
        title_args=FMD_TITLE_ARGS | {"due_date": day0.isoformat()},
    )
    dosed = await dose_through_round(client, owner, task_id, "FMD", day0)
    assert dosed.status_code == 201, dosed.text
    wrong = json_int(json_objects(dosed.json())[0]["id"])
    unlinked = await vaccine(client, owner, goat, day0, target="FMD + HS", product="Other vial")
    assert await event_column(unlinked, "schedule_template_id") is None

    body = await voided_ok(client, owner, wrong, reason="Entered twice")
    assert await coverage(task_id) == {(goat, "FMD"): unlinked}
    assert (await task_row(task_id)).status == "PENDING"
    assert await remaining_units(task_id) == 1
    assert body["catch_ups"] == [] and body["unasked"] == []


async def test_v02c_an_unlinked_et_tt_twin_recovers_an_open_et_round(
    client: httpx.AsyncClient,
) -> None:
    """V02 (c): the same on the ET + HS round's ET with an unlinked 'ET + TT'."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "TWIN-ET")
    await adult(client, owner, "TWIN-ET-2", bucket="RESTING")
    day0 = ago(4)
    task_id = await declared_round(
        farm_id, title=ET_HS_TITLE, title_key="et_hs_premonsoon_round", on=day0
    )
    dosed = await dose_through_round(client, owner, task_id, ET, day0)
    assert dosed.status_code == 201, dosed.text
    wrong = json_int(json_objects(dosed.json())[0]["id"])
    twin = await vaccine(client, owner, goat, day0, target="ET + TT", product="Combined vial")

    await voided_ok(client, owner, wrong, reason="Entered twice")
    assert (await coverage(task_id))[(goat, ET)] == twin


async def unlinked_record(farm_id: int, animal_id: int, target: str, on: date) -> int:
    """A VACCINE record typed with its target only, linked to no programme
    (a legacy import or a camp record keyed in without one)."""
    async with get_sessionmaker()() as db:
        event = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            date=on,
            type="VACCINE",
            disease_target=target,
            product_name="Other vial",
        )
        db.add(event)
        await db.commit()
        return event.id


async def test_v02d_a_precredit_is_kept_by_its_unlinked_same_day_twin(
    client: httpx.AsyncClient,
) -> None:
    """V02 (d), round-1 review (I13, critique #2): one PPR dose entered twice
    on one day, once linked to PPR (W) and once typed 'PPR + Goat Pox' (U,
    linked to no programme). A PPR round declared today pre-credits W.
    Voiding W re-covers the goat from U, which the round's own rule admits as
    a PPR dose: the round does not ask her again, and the preview, the void
    and her schedule agree that she owes nothing (a DONE round asks nothing
    for the same history, V05)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "TW-1")
    # A second goat in another pen keeps the round open.
    await adult(client, owner, "TW-KEEP", bucket="RESTING")
    wrong = await vaccine(client, owner, goat, ago(40), target="PPR", template="PPR")
    twin = await vaccine(
        client, owner, goat, ago(40), target="PPR + Goat Pox", product="Other vial"
    )
    assert await event_column(twin, "schedule_template_id") is None
    task_id = await declared_round(
        farm_id, title=PPR_TITLE, title_key="ppr_vaccination_round", on=farm_today()
    )
    assert await coverage(task_id) == {(goat, "PPR"): wrong}
    assert await remaining_units(task_id) == 1

    previewed = await preview(client, owner, wrong)
    assert previewed.status_code == 200, previewed.text
    assert previewed.json()["catch_ups"] == [] and previewed.json()["unasked"] == []
    assert await coverage(task_id) == {(goat, "PPR"): wrong}

    body = await voided_ok(client, owner, wrong, reason="Duplicate entry")
    assert await coverage(task_id) == {(goat, "PPR"): twin}
    assert await remaining_units(task_id) == 1
    assert body["catch_ups"] == [] and body["unasked"] == []
    assert (await schedule_row(client, owner, goat, "PPR"))["status"] == "DONE"


async def test_v02d_an_unlinked_twin_left_as_a_lone_dose_past_its_booster_is_asked(
    client: httpx.AsyncClient,
) -> None:
    """V02 (d) keeps H0: one FMD dose entered three times on one day, twice
    linked to FMD and once typed 'FMD + HS' (unlinked). Her schedule counts
    the three copies as one dose since health-07 (doses less than 14 days
    apart count once): her booster is overdue.

    hfu-08 re-baseline (register Q1 and Q2: hfu-08 brings the 14-day rule to
    the herd credit, as this test foresaw): the round reads the copies as
    one dose too, a lone FMD dose 40 days old whose booster date has
    passed, so it asks her from the start, as her schedule does. Voiding
    the newer linked copy, then the older one, leaves her asked by the open
    round: no coverage changes and no catch-up is needed. Before, the round
    pre-credited the newer linked copy (the older one priming it), the
    first void re-covered her from the unlinked copy and asked the booster
    on a catch-up, and the second left the unlinked copy a lone dose past
    its booster date, which the round then asked."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "PEN-3U")
    await adult(client, owner, "PEN-3U-KEEP", bucket="RESTING")
    given = ago(40)
    older = await dose(client, owner, goat, "FMD", given)
    newer = await dose(client, owner, goat, "FMD", given)
    await vaccine(client, owner, goat, given, target="FMD + HS", product="Other vial")
    task_id = await declared_round(
        farm_id,
        title=FMD_ROUND_TITLE,
        title_key="fmd_vaccination_round",
        on=farm_today(),
        title_args=FMD_TITLE_ARGS | {"due_date": farm_today().isoformat()},
    )
    assert await coverage(task_id) == {}
    assert await remaining_units(task_id) == 2
    assert (await schedule_row(client, owner, goat, "FMD"))["status"] == "OVERDUE"

    for copy in (newer, older):
        body = await voided_ok(client, owner, copy, reason="Pen entered three times")
        assert await coverage(task_id) == {}
        assert await remaining_units(task_id) == 2
        assert body["catch_ups"] == [] and body["unasked"] == []
        assert (await schedule_row(client, owner, goat, "FMD"))["status"] == "OVERDUE"


async def test_v02d_a_course_rounds_precredit_is_kept_by_its_unlinked_twin(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """V02 (d) on the kids' course: the 4-month first-dose round pre-credits
    a buckling's PPR from his linked camp record W; the same dose was also
    keyed in as 'PPR + Goat Pox' with no programme (U). Voiding W re-covers
    his PPR from U by the course's own valid-dose rule; Goat Pox, which the
    course reads from linked records only, is still asked as before."""
    owner, farm_id, buckling, _doeling = await farm_with_kids(client, date(2025, 7, 26))
    kid = json_int(buckling["id"])
    wrong = await seed_dose(farm_id, kid, "PPR", date(2025, 11, 27))
    twin = await unlinked_record(farm_id, kid, "PPR + Goat Pox", date(2025, 11, 27))
    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    (first,) = await first_dose_rounds(farm_id, FOUR_MONTH)
    assert await coverage(first.id) == {(kid, "PPR"): wrong}
    remaining = await remaining_units(first.id)

    await voided_ok(client, owner, wrong, reason="Duplicate entry", ask_again=False)
    assert await coverage(first.id) == {(kid, "PPR"): twin}
    assert await remaining_units(first.id) == remaining
    assert (await task_row(first.id)).status == "PENDING"


async def test_v02e_a_same_day_unlinked_record_entered_after_the_void_does_not_close_the_round(
    client: httpx.AsyncClient,
) -> None:
    """V02 (e), documented: an open whole-herd round reads linked doses only
    (health-06 will teach it more). Recording the combined text from the
    goat's page after the void leaves it asking; recording with the FMD
    programme chosen closes it."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "REVERSE")
    await adult(client, owner, "REVERSE-2", bucket="RESTING")
    await dose(client, owner, goat, "FMD", ago(200))
    day0 = ago(5)
    task_id = await declared_round(
        farm_id,
        title=FMD_ROUND_TITLE,
        title_key="fmd_vaccination_round",
        on=day0,
        title_args=FMD_TITLE_ARGS | {"due_date": day0.isoformat()},
    )
    dosed = await dose_through_round(client, owner, task_id, "FMD", day0)
    wrong = json_int(json_objects(dosed.json())[0]["id"])
    await voided_ok(client, owner, wrong)
    await vaccine(client, owner, goat, day0, target="FMD + HS", product="Other vial")
    assert await coverage(task_id) == {}
    linked = await dose(client, owner, goat, "FMD", day0)
    assert await coverage(task_id) == {(goat, "FMD"): linked}


async def test_v03_a_pen_entered_twice_loses_the_open_rounds_primed_credit(
    client: httpx.AsyncClient,
) -> None:
    """V03, round 1's exact test: two adults, each with two FMD doses dated
    today-40, an FMD round snapshotted today. Voiding the newer copy of one
    and the older copy of the other leaves both asked, and both schedules
    show the booster owed.

    hfu-08 re-baseline (register Q1 and Q2: copies less than 14 days apart
    are one dose for the herd credit too): each goat's copies are one lone
    dose whose booster date has passed, so the round asks both from the
    start and neither void changes it. Before, the round credited the newer
    copy of each (two copies primed each other) until the voids."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    given = ago(40)
    goats: list[int] = []
    copies: list[tuple[int, int]] = []
    for tag in ("PEN-1", "PEN-2"):
        goat = await adult(client, owner, tag)
        goats.append(goat)
        copies.append(
            (
                await dose(client, owner, goat, "FMD", given),
                await dose(client, owner, goat, "FMD", given),
            )
        )
    task_id = await declared_round(
        farm_id,
        title=FMD_ROUND_TITLE,
        title_key="fmd_vaccination_round",
        on=farm_today(),
        title_args=FMD_TITLE_ARGS | {"due_date": farm_today().isoformat()},
    )
    assert await coverage(task_id) == {}
    assert await remaining_units(task_id) == 2
    body = await voided_ok(client, owner, copies[1][1], reason="Pen entered twice")
    assert body["catch_ups"] == [] and body["unasked"] == []
    body = await voided_ok(client, owner, copies[0][0], reason="Pen entered twice")
    assert body["catch_ups"] == [] and body["unasked"] == []
    assert await coverage(task_id) == {}
    assert await remaining_units(task_id) == 2
    for goat in goats:
        assert (await schedule_row(client, owner, goat, "FMD"))["status"] == "OVERDUE"


async def test_v03_a_pen_entered_three_times_keeps_its_credit_while_one_copy_is_left(
    client: httpx.AsyncClient,
) -> None:
    """hfu-08 re-baseline (register Q1 and Q2: copies less than 14 days apart
    are one dose for the herd credit). Three copies of one FMD booster 20
    days ago, after a first dose 60 days ago: the round credits the newest
    copy, keeps that credit while any copy is left, and asks her once the
    last is voided (her first dose alone is a lone dose past its booster).
    Before, three copies of a lone dose 40 days old were credited, two
    copies priming each other, until only one was left."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "PEN-3X")
    await dose(client, owner, goat, "FMD", ago(60))
    given = ago(20)
    first, second, third = [await dose(client, owner, goat, "FMD", given) for _ in range(3)]
    task_id = await declared_round(
        farm_id,
        title=FMD_ROUND_TITLE,
        title_key="fmd_vaccination_round",
        on=farm_today(),
        title_args=FMD_TITLE_ARGS | {"due_date": farm_today().isoformat()},
    )
    assert await coverage(task_id) == {(goat, "FMD"): third}
    await voided_ok(client, owner, first)
    assert await coverage(task_id) == {(goat, "FMD"): third}
    await voided_ok(client, owner, second)
    assert await coverage(task_id) == {(goat, "FMD"): third}
    body = await voided_ok(client, owner, third)
    assert await coverage(task_id) == {}
    assert await remaining_units(task_id) == 1
    assert body["catch_ups"] == [] and body["unasked"] == []
    assert (await schedule_row(client, owner, goat, "FMD"))["status"] == "OVERDUE"


async def test_v04_a_closed_round_keeps_its_coverage_and_the_lone_dose_is_asked(
    client: httpx.AsyncClient,
) -> None:
    """V04: a DONE FMD round credited the newer copy; voiding the older copy
    leaves the closed round's coverage (it cites a live record), and the goat
    gets a schedule-rule FMD catch-up (lone dose, booster date passed).

    hfu-08 re-baseline (register Q1 and Q2: copies less than 14 days apart
    are one dose for the herd credit): the round is snapshotted 30 days
    ago, while the lone dose's booster date was still ahead, so it credits
    the newer copy. Before, it was snapshotted 2 days ago, and the two
    copies primed each other."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "CLOSED-PEN")
    older = await dose(client, owner, goat, "FMD", ago(40))
    newer = await dose(client, owner, goat, "FMD", ago(40))
    task_id = await declared_round(
        farm_id,
        title=FMD_ROUND_TITLE,
        title_key="fmd_vaccination_round",
        on=ago(30),
        title_args=FMD_TITLE_ARGS | {"due_date": ago(30).isoformat()},
    )
    assert await coverage(task_id) == {(goat, "FMD"): newer}
    await close_round(task_id)
    body = await voided_ok(client, owner, older, reason="Pen entered twice")
    assert await coverage(task_id) == {(goat, "FMD"): newer}
    assert (await task_row(task_id)).status == "DONE"
    assert catch_up_sets(body) == [(["FMD"], [], [goat])]
    assert_never_silent(body, {(goat, "FMD")})


# ---------------------------------------------------------------------------
# Closed rounds: the herd rule, anchored on the day the round took her in
# ---------------------------------------------------------------------------
async def goat_pox_round_done(
    client: httpx.AsyncClient, owner: Headers, goat: int, snapshot: date
) -> tuple[int, int]:
    """A Goat Pox round declared on ``snapshot``, the goat dosed through it
    that day (E), closed DONE. Returns (task, E)."""
    farm_id = int(owner["X-Farm-Id"])
    task_id = await declared_round(
        farm_id, title=GOAT_POX_TITLE, title_key="goat_pox_round", on=snapshot
    )
    if goat in await round_targets(task_id) and (goat, "Goat Pox") not in await coverage(task_id):
        dosed = await dose_through_round(client, owner, task_id, "Goat Pox", snapshot)
        assert dosed.status_code == 201, dosed.text
    covered = await coverage(task_id)
    if (await task_row(task_id)).status == "PENDING":
        await close_round(task_id)
    return task_id, covered[(goat, "Goat Pox")]


async def test_v05_a_done_rounds_lost_dose_gets_one_herd_catch_up_anchored_on_its_day(
    client: httpx.AsyncClient,
) -> None:
    """V05 (spec 7): the herd rule, anchor S."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "POX-1")
    snapshot = ago(30)
    task_id, event_id = await goat_pox_round_done(client, owner, goat, snapshot)

    body = await voided_ok(client, owner, event_id)
    (catch_up,) = await catch_up_rounds(farm_id)
    assert body["catch_up_task_id"] == catch_up.id
    assert catch_up_sets(body) == [(["Goat Pox"], ["Goat Pox"], [goat])]
    assert catch_up.status == "PENDING" and catch_up.due_date == farm_today()
    assert catch_up.animal_id is None and catch_up.purchase_batch_id is None
    assert catch_up.title_args == {
        "components": ["Goat Pox"],
        "herd_components": ["Goat Pox"],
        "herd_anchors": {"Goat Pox": snapshot.isoformat()},
        "animal_ids": [goat],
        "source_event_ids": [event_id],
        "due_date": farm_today().isoformat(),
    }
    assert await required_components(catch_up.id) == ["Goat Pox"]
    assert await round_targets(catch_up.id) == [goat]
    assert (await task_row(task_id)).status == "DONE"
    assert_never_silent(body, {(goat, "Goat Pox")})


async def test_v05_unticking_ask_again_issues_no_duty_and_lists_the_gap(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "POX-OFF")
    _task, event_id = await goat_pox_round_done(client, owner, goat, ago(30))
    body = await voided_ok(client, owner, event_id, ask_again=False)
    assert body["catch_ups"] == []
    assert unasked_lines(body) == [(goat, "Goat Pox", "ASK_AGAIN_OFF")]
    assert await catch_up_rounds(farm_id) == []


@pytest.mark.parametrize(
    ("snapshot_ago", "earlier", "asked"),
    [
        # Goat Pox repeats every 36 months since health-07 (register
        # H07-VALUES), so a herd round's half window is 18 months.
        # Earlier doses inside it on the round's day: the round would have
        # credited them, and her schedule is current.
        (30, (120, 95), False),
        # Earlier doses outside the window on the round's day but current on
        # her schedule: the herd cycle the round applied asks it (O2).
        (30, (760, 735), True),
        # Critique #1: the round snapshotted 200 days ago; the doses are
        # inside its window then (and outside it today): nothing.
        (200, (650, 625), False),
    ],
    ids=["inside-window", "outside-window-herd-cycle", "anchored-on-the-round-day"],
)
async def test_v05_a_closed_round_judges_the_goat_as_on_the_day_it_took_her_in(
    client: httpx.AsyncClient, snapshot_ago: int, earlier: tuple[int, int], asked: bool
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "POX-AN")
    for days in earlier:
        await seed_dose(farm_id, goat, "Goat Pox", ago(days))
    wrong = await seed_dose(farm_id, goat, "Goat Pox", ago(snapshot_ago + 10))
    task_id = await declared_round(
        farm_id, title=GOAT_POX_TITLE, title_key="goat_pox_round", on=ago(snapshot_ago)
    )
    assert (await coverage(task_id))[(goat, "Goat Pox")] == wrong
    await close_round(task_id)
    body = await voided_ok(client, owner, wrong)
    if asked:
        assert catch_up_sets(body) == [(["Goat Pox"], ["Goat Pox"], [goat])]
    else:
        assert body["catch_ups"] == [] and body["unasked"] == []
    assert_never_silent(body, {(goat, "Goat Pox")}, quiet=set() if asked else {(goat, "Goat Pox")})


async def test_v05_an_under_age_kid_is_reported_age_and_is_never_a_target(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    kid = json_int((await make_kid(client, owner, "POX-KID", sex="F", born=ago(60)))["id"])
    wrong = await seed_dose(farm_id, kid, "Goat Pox", ago(2))
    body = await voided_ok(client, owner, wrong)
    assert body["catch_ups"] == []
    assert unasked_lines(body) == [(kid, "Goat Pox", "AGE")]
    assert await catch_up_rounds(farm_id) == []


# ---------------------------------------------------------------------------
# Vet exclusions hold (round 2)
# ---------------------------------------------------------------------------
async def test_v06_a_goat_an_open_round_excluded_is_reported_not_asked(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "EXCL-1")
    # A second goat in another pen keeps the round open after the exclusion.
    await adult(client, owner, "EXCL-1B", bucket="RESTING")
    old = await dose(client, owner, goat, "PPR", ago(200))
    task_id = await herd_round(
        farm_id, title_key="ppr_vaccination_round", title=PPR_TITLE, snapshot_day=farm_today()
    )
    # herd-round-deferrals-and-spacing re-baseline (pa-23 part 4): the vet's
    # 'wait' is a NOT_ELIGIBLE exclusion, which ends the dose; an OTHER one
    # would be owed at the next session, so asked.
    excluded = await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        json={
            "animal_ids": [goat],
            "reason": "Late pregnancy, vet said wait",
            "exclusion_kind": "NOT_ELIGIBLE",
        },
        headers=owner,
    )
    assert excluded.status_code == 200, excluded.text
    body = await voided_ok(client, owner, old)
    assert body["catch_ups"] == []
    assert unasked_lines(body) == [(goat, "PPR", "EXCLUDED")]
    assert await catch_up_rounds(farm_id) == []


async def test_v06_an_exclusion_on_another_vaccines_round_does_not_hold_the_catch_up(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "EXCL-2")
    old = await dose(client, owner, goat, "PPR", ago(200))
    pox = await herd_round(
        farm_id, title_key="goat_pox_round", title=GOAT_POX_TITLE, snapshot_day=farm_today()
    )
    excluded = await client.post(
        f"/api/health/rounds/{pox}/exclusions",
        json={"animal_ids": [goat], "reason": "Weak, vet said wait"},
        headers=owner,
    )
    assert excluded.status_code == 200, excluded.text
    body = await voided_ok(client, owner, old)
    assert catch_up_sets(body) == [(["PPR"], [], [goat])]


# ---------------------------------------------------------------------------
# Quarantine arrivals (rounds 3 and 6)
# ---------------------------------------------------------------------------
async def batch_duty(farm_id: int, batch_id: int, title_key: str) -> Task:
    return next(
        task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key == title_key
    )


async def record_batch_duty(
    client: httpx.AsyncClient, owner: Headers, batch_id: int, duty: Task, on: date
) -> list[JsonObject]:
    previewed = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "task_id": duty.id,
            # herd-round-deferrals-and-spacing: reviewed on the day it is
            # recorded, as the writer judges the deferrals.
            "event_date": on.isoformat(),
        },
        headers=owner,
    )
    assert previewed.status_code == 200, previewed.text
    return await record(
        client,
        owner,
        {
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": previewed.json()["target_animal_ids"],
            "type": duty.category,
            "product_name": "Protocol dose",
            "task_id": duty.id,
            "date": on.isoformat(),
            "et_repeat_acknowledged": True,
        },
    )


async def test_v07_an_arrivals_voided_ppr_waits_for_her_pending_day_10_duty(
    client: httpx.AsyncClient,
) -> None:
    """V07, round 3: no catch-up and no line while the day-11 step will dose
    her; its review lists her again. quarantine-v2 round A, repair 1
    re-baseline (S1, S2): the step's day, a week after the day-4 drench."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    # quarantine-v2 round A, repair 1 re-baseline (S1, S2): bought 10 days
    # ago, so today is the PPR step's day 11, a week after the day-4 drench.
    batch_id = await purchase_batch(client, owner, ago(10), count=3)
    arrivals = await batch_animals(batch_id)
    await seed_quarantine_drench(batch_id)
    # The wrong entry was given anyway: a bought adult doe with no adult PPR
    # dose and no service may be in kid (PPR_PREGNANCY_DAY_UNKNOWN).
    wrong = await vaccine(
        client,
        owner,
        arrivals[1],
        ago(0),
        target="PPR",
        template="PPR",
        given_anyway={arrivals[1]: {"PPR_PREGNANCY_DAY_UNKNOWN"}},
    )
    body = await voided_ok(client, owner, wrong)
    assert body["catch_ups"] == [] and body["unasked"] == []
    duty = await batch_duty(farm_id, batch_id, "quarantine_ppr_vaccine")
    assert duty.due_date == ago(0)
    review = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": duty.id},
        headers=owner,
    )
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == arrivals
    assert review.json()["already_dosed"] == []


async def test_v07_a_wrong_pen_ppr_entry_on_quarantine_asks_nothing_for_any_arrival(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id = await purchase_batch(client, owner, ago(3), count=3)
    arrivals = await batch_animals(batch_id)
    # quarantine-v2 round A, repair 1 re-baseline (S4): a pen entry of a
    # vaccine on QUARANTINE is refused while batch goats are there (their
    # vaccines come from their steps), so no wrong entry is saved to void and
    # nothing is asked for any arrival.
    previewed = await client.post(
        "/api/health/events/preview",
        json={"scope": "bucket", "bucket": "QUARANTINE"},
        headers=owner,
    )
    assert previewed.status_code == 200, previewed.text
    refused = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": previewed.json()["target_animal_ids"],
            "type": "VACCINE",
            "disease_target": "PPR",
            "schedule_template_name": "PPR",
            "product_name": "Raksha PPR",
            "date": ago(1).isoformat(),
        },
        headers=owner,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == QUARANTINE_PEN_VACCINE_DETAIL
    async with get_sessionmaker()() as db:
        assert (
            await db.execute(
                select(func.count())
                .select_from(HealthEvent)
                .where(HealthEvent.animal_id.in_(arrivals))
            )
        ).scalar_one() == 0
    assert await catch_up_rounds(farm_id) == []
    del batch_id


async def test_v07_a_voided_protocol_dose_is_asked_again_once_its_duty_is_done(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id = await purchase_batch(client, owner, ago(12), count=2)
    arrivals = await batch_animals(batch_id)
    # quarantine-v2 round A, repair 1 re-baseline (S2): the day-4 drench first.
    await seed_quarantine_drench(batch_id)
    duty = await batch_duty(farm_id, batch_id, "quarantine_ppr_vaccine")
    rows = await record_batch_duty(client, owner, batch_id, duty, duty.due_date)
    assert (await task_row(duty.id)).status == "DONE"
    first = next(row for row in rows if json_int(row["animal_id"]) == arrivals[0])
    body = await voided_ok(client, owner, json_int(first["id"]), reason="Recorded twice")
    assert catch_up_sets(body) == [(["PPR"], [], [arrivals[0]])]


async def test_v11_an_arrivals_et_tt_voids_wait_for_her_day_20_duty(
    client: httpx.AsyncClient,
) -> None:
    """V11, round 6: an arrival's unlinked 'ET + TT' or linked Tetanus record
    voided on day 3 asks nothing (the batch's ET + TT dose 1 step gives ET
    and TT). quarantine-v2 round A, repair 1 re-baseline (S1, S4): the step is
    the day-4 dose 1, and a pen entry of a vaccine on QUARANTINE is refused
    while batch goats are there, so no wrong pen entry is saved to void."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id = await purchase_batch(client, owner, ago(3), count=2)
    arrivals = await batch_animals(batch_id)
    combined = await vaccine(client, owner, arrivals[0], ago(1), target="ET + TT")
    body = await voided_ok(client, owner, combined)
    assert body["catch_ups"] == [] and body["unasked"] == []
    tetanus = await vaccine(client, owner, arrivals[1], ago(1), target="Tetanus", template=TT)
    body = await voided_ok(client, owner, tetanus)
    assert body["catch_ups"] == [] and body["unasked"] == []
    previewed = await client.post(
        "/api/health/events/preview",
        json={"scope": "bucket", "bucket": "QUARANTINE"},
        headers=owner,
    )
    assert previewed.status_code == 200, previewed.text
    refused = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": previewed.json()["target_animal_ids"],
            "type": "VACCINE",
            "disease_target": "ET + TT",
            "product_name": "Combined vial",
            "date": ago(1).isoformat(),
            "et_repeat_acknowledged": True,
        },
        headers=owner,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == QUARANTINE_PEN_VACCINE_DETAIL
    assert await catch_up_rounds(farm_id) == []


async def test_v11_after_day_20_a_wrong_et_tt_asks_nothing_and_the_schedule_shows_tt(
    client: httpx.AsyncClient,
) -> None:
    """V11 done-duty case and V14: the batch's ET-linked ET + TT record counts
    for ET and TT (record_programme_names), on the schedule and for the void.
    quarantine-v2 round A, repair 1 re-baseline (S1): the day-4 ET + TT dose 1
    step (the day-25 booster, still pending, asks her ET + TT again)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id = await purchase_batch(client, owner, ago(25), count=1)
    (arrival,) = await batch_animals(batch_id)
    duty = await batch_duty(farm_id, batch_id, "quarantine_et_dose1")
    await record_batch_duty(client, owner, batch_id, duty, duty.due_date)
    assert (await schedule_row(client, owner, arrival, TT))["status"] == "DONE"
    assert (await schedule_row(client, owner, arrival, TT))["last_done"] == (
        duty.due_date.isoformat()
    )
    wrong = await vaccine(client, owner, arrival, ago(1), target="ET + TT")
    body = await voided_ok(client, owner, wrong)
    assert body["catch_ups"] == [] and body["unasked"] == []


async def test_v12_an_arrivals_conditional_half_is_owed_by_no_one(
    client: httpx.AsyncClient,
) -> None:
    """V12 (N1, N7): an arrival's voided 'ET + HS' and 'FMD + HS': ET and FMD
    wait for their duties, and HS, CONDITIONAL since health-07 (register
    H07-TIERS), is owed by no one, so nothing is reported for it (before
    health-07 it was reported QUARANTINE, never asked in the rest days)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id = await purchase_batch(client, owner, ago(3), count=1)
    (arrival,) = await batch_animals(batch_id)
    et_hs = await vaccine(client, owner, arrival, ago(1), target="ET + HS")
    previewed = await preview(client, owner, et_hs)
    assert previewed.status_code == 200, previewed.text
    assert unasked_lines(json_object(previewed.json())) == []
    first = await voided_ok(client, owner, et_hs)
    fmd_hs = await vaccine(client, owner, arrival, ago(1), target="FMD + HS")
    second = await voided_ok(client, owner, fmd_hs)
    for body in (first, second):
        assert body["catch_ups"] == [] and body["unasked"] == []
        assert_never_silent(body, set(), quiet={(arrival, HS)})
    assert await catch_up_rounds(farm_id) == []
    assert (await schedule_row(client, owner, arrival, HS))["status"] == "NOT_APPLICABLE"


async def test_v24_an_early_release_is_refused_while_day_20_is_pending(
    client: httpx.AsyncClient,
) -> None:
    """V24 (N6): an arrival's voided 'ET + TT' asks nothing, and the release
    cannot run before the day-20 duty that gives TT is done."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id = await purchase_batch(client, owner, ago(3), count=1)
    (arrival,) = await batch_animals(batch_id)
    wrong = await vaccine(client, owner, arrival, ago(1), target="ET + TT")
    body = await voided_ok(client, owner, wrong)
    assert body["catch_ups"] == [] and body["unasked"] == []
    release = next(
        task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.category == "BUCKET_MOVE"
    )
    refused = await client.post(f"/api/tasks/{release.id}/complete", headers=owner)
    assert refused.status_code in (409, 422), refused.text


async def test_v28_an_arrival_left_out_of_her_fmd_duty_is_caught_up(
    client: httpx.AsyncClient,
) -> None:
    """V28 (critique #4): an arrival dosed with FMD on day 5 (the vet's
    order) is left out of her day-11 FMD dose 1 step (hfu-17). A wrong FMD on
    day 33 voided on day 35. quarantine-v2 round A, repair 1 re-baseline (S9):
    her lone day-5 dose is boosted in quarantine by the day-39 FMD booster
    step, which lists her (her first dose 21 or more days old), so the void
    asks nothing for her (v1 caught her up today)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id = await purchase_batch(client, owner, ago(34), count=2)
    arrivals = await batch_animals(batch_id)
    await seed_dose(farm_id, arrivals[0], "FMD", ago(30))
    wrong = await seed_dose(farm_id, arrivals[0], "FMD", ago(2))
    body = await voided_ok(client, owner, wrong)
    assert catch_up_sets(body) == []
    booster = await batch_duty(farm_id, batch_id, "quarantine_fmd_booster")
    booster_review = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": booster.id},
        headers=owner,
    )
    assert booster_review.status_code == 200, booster_review.text
    listed = set(booster_review.json()["target_animal_ids"]) | {
        item["animal_id"] for item in booster_review.json()["deferred"]
    }
    assert arrivals[0] in listed
    # The control arrival with no FMD since purchase: her duty asks her.
    # herd-round-deferrals-and-spacing re-baseline: her day-20 ET + Tetanus
    # duty is still pending, so the one deferral rule holds her FMD until 7
    # days after it (register CAL-FMD): the review lists her as left out, for
    # FMD_CLOSTRIDIAL_SPACING, not as one to dose.
    duty = await batch_duty(farm_id, batch_id, "quarantine_fmd_vaccine")
    review = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": duty.id},
        headers=owner,
    )
    assert review.json()["target_animal_ids"] == []
    assert [(item["animal_id"], item["reason"]) for item in review.json()["deferred"]] == [
        (arrivals[1], "FMD_CLOSTRIDIAL_SPACING")
    ]


# ---------------------------------------------------------------------------
# No round involved: the goat's own schedule (round 3)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("live", "wrong", "programme", "asked"),
    [
        ([240], 30, "PPR", False),
        ([150, 125], 20, "FMD", False),
        # PPR repeats every 36 months since health-07 (register H07-VALUES).
        ([1200], 30, "PPR", True),
    ],
    ids=["ppr-current", "fmd-boosted-current", "ppr-old-control"],
)
async def test_v08_a_remaining_dose_current_on_her_schedule_asks_nothing(
    client: httpx.AsyncClient, live: list[int], wrong: int, programme: str, asked: bool
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, f"SCHED-{programme}", age_days=1500)
    for days in live:
        await seed_dose(farm_id, goat, programme, ago(days))
    mistyped = await seed_dose(farm_id, goat, programme, ago(wrong))
    body = await voided_ok(client, owner, mistyped)
    if asked:
        assert catch_up_sets(body) == [([programme], [], [goat])]
    else:
        assert body["catch_ups"] == [] and body["unasked"] == []
        row = await schedule_row(client, owner, goat, programme)
        assert row["status"] == "DONE"


@pytest.mark.parametrize(("next_due_in", "asked"), [(-10, True), (30, False)])
async def test_v08_a_vet_set_next_due_date_on_the_remaining_dose_decides(
    client: httpx.AsyncClient, next_due_in: int, asked: bool
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "VET-DATE")
    await seed_dose(farm_id, goat, "PPR", ago(100), next_due=farm_today() + timedelta(next_due_in))
    mistyped = await seed_dose(farm_id, goat, "PPR", ago(5))
    body = await voided_ok(client, owner, mistyped)
    assert bool(body["catch_ups"]) is asked


# ---------------------------------------------------------------------------
# Programmes that never repeat, and vaccines on no programme (rounds 4, 5)
# ---------------------------------------------------------------------------
async def pre_kidding(
    client: httpx.AsyncClient, owner: Headers, doe: int, on: date, product: str = "ET-TT"
) -> int:
    return await vaccine(
        client, owner, doe, on, target=ET_TT, template=PRE_KIDDING, product=product
    )


async def test_v09_a_voided_pre_kidding_dose_is_reported_never_asked(
    client: httpx.AsyncClient,
) -> None:
    """V09 (H8-H10): the booster voided with the first dose live, this
    pregnancy's dose voided with an earlier pregnancy's live, a lone dose:
    each reports 'ET + TT pre-kidding' NOT_ASKED_AGAIN, never TT.

    hfu-08 re-baseline (register Q4: the pre-kidding dose counts as ET and
    TT everywhere): each was also an ET dose, so, as for any ET dose, the
    preview and the void ask ET again on a catch-up when her ET row then
    owes it: not for the booster voided with the first dose live (that
    dose's booster date, 28 days on, is still ahead), but for this
    pregnancy's dose voided with only the earlier pregnancy's live (a lone
    ET dose 330 days old, its booster overdue) and for the lone dose (no ET
    dose left). Tetanus is TRIGGERED since health-07, owed by no schedule.
    Before hfu-08 no preview or void here offered a catch-up."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    first = await adult(client, owner, "PK-1")
    await pre_kidding(client, owner, first, ago(15))
    booster = await pre_kidding(client, owner, first, farm_today())
    earlier = await adult(client, owner, "PK-2")
    await pre_kidding(client, owner, earlier, ago(330))
    this_one = await pre_kidding(client, owner, earlier, ago(5))
    lone = await adult(client, owner, "PK-3")
    only = await pre_kidding(client, owner, lone, ago(5))
    cases: list[tuple[int, int, list[tuple[list[str], list[str], list[int]]]]] = [
        (first, booster, []),
        (earlier, this_one, [([ET], [], [earlier])]),
        (lone, only, [([ET], [], [lone])]),
    ]
    for doe, event_id, asked in cases:
        previewed = json_object((await preview(client, owner, event_id)).json())
        assert catch_up_sets(previewed) == asked, doe
        body = await voided_ok(client, owner, event_id)
        assert catch_up_sets(body) == asked, doe
        assert unasked_lines(body) == [(doe, PRE_KIDDING, "NOT_ASKED_AGAIN")]
    assert len(await catch_up_rounds(farm_id)) == 2


async def test_v09_a_pre_kidding_dose_entered_twice_keeps_its_twin(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await adult(client, owner, "PK-TWIN")
    copy = await pre_kidding(client, owner, doe, ago(5))
    await pre_kidding(client, owner, doe, ago(5))
    body = await voided_ok(client, owner, copy)
    assert body["catch_ups"] == [] and body["unasked"] == []


async def test_v10_an_unlinked_combined_record_asks_again_only_what_her_schedule_owes(
    client: httpx.AsyncClient,
) -> None:
    """V10 (H11, H12): an unlinked 'ET + TT' at today-10 on an adult. ET is
    asked again; tetanus, TRIGGERED since health-07 (register H07-TIERS:
    after a wound, surgery or a hard kidding), is owed by no schedule, so
    nothing asks it."""
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "COMBO-1")
    wrong = await vaccine(client, owner, goat, ago(10), target="ET + TT")
    assert await event_column(wrong, "schedule_template_id") is None
    previewed = json_object((await preview(client, owner, wrong)).json())
    assert [row["components"] for row in previewed["catch_ups"]] == [[ET]]
    assert unasked_lines(previewed, "unasked_without_ask_again") == [
        (goat, ET, "ASK_AGAIN_OFF"),
    ]
    body = await voided_ok(client, owner, wrong)
    assert catch_up_sets(body) == [([ET], [], [goat])]
    assert_never_silent(body, {(goat, ET), (goat, TT)}, quiet={(goat, TT)})


async def test_v10_without_ask_again_both_halves_are_listed(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "COMBO-2")
    wrong = await vaccine(client, owner, goat, ago(10), target="PPR + Goat Pox")
    body = await voided_ok(client, owner, wrong, ask_again=False)
    assert body["catch_ups"] == []
    assert unasked_lines(body) == [
        (goat, "Goat Pox", "ASK_AGAIN_OFF"),
        (goat, "PPR", "ASK_AGAIN_OFF"),
    ]


async def test_v10_a_vaccine_on_no_programme_is_reported_by_its_name(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "RABIES-1")
    wrong = await vaccine(client, owner, goat, ago(10), target="Rabies", product="Raksharab")
    body = await voided_ok(client, owner, wrong)
    assert body["catch_ups"] == []
    assert unasked_lines(body) == [(goat, "Rabies", "NOT_ASKED_AGAIN")]
    # A same-day twin stands for it: nothing.
    twin_goat = await adult(client, owner, "RABIES-2")
    first = await vaccine(client, owner, twin_goat, ago(10), target="Rabies", product="Raksharab")
    await vaccine(client, owner, twin_goat, ago(10), target="Rabies", product="Raksharab")
    body = await voided_ok(client, owner, first)
    assert body["catch_ups"] == [] and body["unasked"] == []


async def test_v10_ppr_plus_rabies_asks_ppr_and_reports_rabies(
    client: httpx.AsyncClient,
) -> None:
    """V10 (N4): the half on no programme is never dropped silently."""
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "PPR-RAB")
    wrong = await vaccine(client, owner, goat, ago(10), target="PPR + Rabies")
    body = await voided_ok(client, owner, wrong)
    assert catch_up_sets(body) == [(["PPR"], [], [goat])]
    assert unasked_lines(body) == [(goat, "Rabies", "NOT_ASKED_AGAIN")]
    assert_never_silent(body, {(goat, "PPR"), (goat, "Rabies")})


async def test_v10_an_unlinked_combined_pen_entered_twice_keeps_its_twin(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "COMBO-TWIN")
    wrong = await vaccine(client, owner, goat, ago(10), target="ET + TT")
    await vaccine(client, owner, goat, ago(10), target="ET + TT")
    body = await voided_ok(client, owner, wrong)
    assert body["catch_ups"] == [] and body["unasked"] == []


async def test_v14_schedule_evidence_reads_combined_records_both_ways(
    client: httpx.AsyncClient,
) -> None:
    """V14 (N2, N5): a TT-linked 'ET + TT' shows ET DONE; voiding a standalone
    TT while an ET-linked 'ET + TT' is live asks nothing; voiding an ET-linked
    'ET + TT' the goat's only ET and TT rested on asks ET by her schedule
    (tetanus is TRIGGERED since health-07: no schedule asks it)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    tt_linked = await adult(client, owner, "TT-LINK")
    await vaccine(client, owner, tt_linked, ago(30), target="ET + TT", template=TT)
    assert (await schedule_row(client, owner, tt_linked, ET))["last_done"] == ago(30).isoformat()

    goat = await adult(client, owner, "ET-LINK")
    combined = await vaccine(client, owner, goat, ago(60), target="ET + TT", template=ET)
    await seed_dose(farm_id, goat, ET, ago(35))
    standalone = await vaccine(client, owner, goat, ago(20), target="Tetanus", template=TT)
    body = await voided_ok(client, owner, standalone)
    assert body["catch_ups"] == [] and body["unasked"] == []

    only = await adult(client, owner, "ET-ONLY")
    sole = await vaccine(client, owner, only, ago(10), target="ET + TT", template=ET)
    body = await voided_ok(client, owner, sole)
    assert catch_up_sets(body) == [([ET], [], [only])]
    del combined


async def test_v15_one_catch_up_per_owed_set_and_age_per_pair(
    client: httpx.AsyncClient,
) -> None:
    """V15 (N3): an entry voided whole with a 3-month kid (owes ET, first
    given at 2 months, and is too young for PPR, at 4 months since health-07)
    and an adult (owes both): two catch-ups, {ET}: [kid] and {ET, PPR}:
    [adult]; the kid's PPR is AGE."""
    owner = await owner_with_farm(client)
    kid = json_int((await make_kid(client, owner, "MIX-KID", sex="M", born=ago(100)))["id"])
    grown = await adult(client, owner, "MIX-ADULT", bucket="MALE_KIDS", sex="M", age_days=400)
    rows = await record_pen(
        client,
        owner,
        "MALE_KIDS",
        type="VACCINE",
        disease_target="ET + PPR",
        product_name="Wrong vial",
        date=ago(3).isoformat(),
    )
    body = await voided_ok(client, owner, json_int(rows[0]["id"]), scope="entry")
    assert sorted(catch_up_sets(body)) == sorted([([ET], [], [kid]), ([ET, "PPR"], [], [grown])])
    assert unasked_lines(body) == [(kid, "PPR", "AGE")]
    assert_never_silent(body, {(kid, "PPR"), (kid, ET), (grown, "PPR"), (grown, ET)})


# ---------------------------------------------------------------------------
# The catch-up round (V16) and the record route (V17)
# ---------------------------------------------------------------------------
def test_v16_the_catch_up_is_a_retained_herd_round_no_release_joins() -> None:
    assert CATCH_UP_KEY in CADENCE_HERD_ROUND_KEYS
    assert CATCH_UP_KEY in _RELEASE_IGNORES_ROUND_KEYS


async def lost_ppr(
    client: httpx.AsyncClient,
    owner: Headers,
    tag: str,
    *,
    bucket: str = "FOUNDATION",
    age_days: int = 900,
) -> tuple[int, JsonObject]:
    """An adult whose only PPR record (today-10, mistyped) is voided: a
    schedule-rule PPR catch-up lists her. Returns (goat, void body)."""
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, tag, bucket=bucket, age_days=age_days)
    wrong = await seed_dose(farm_id, goat, "PPR", ago(10))
    body = await voided_ok(client, owner, wrong)
    assert catch_up_sets(body) == [(["PPR"], [], [goat])]
    return goat, body


async def test_v16_an_off_round_dose_closes_the_catch_up(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat, body = await lost_ppr(client, owner, "CU-OFF")
    catch_up_id = json_int(body["catch_up_task_id"])
    await dose(client, owner, goat, "PPR", farm_today())
    assert (await task_row(catch_up_id)).status == "DONE"


async def test_v16_a_goat_already_asked_by_a_catch_up_gets_no_second_round(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat, _body = await lost_ppr(client, owner, "CU-TWICE")
    again = await seed_dose(farm_id, goat, "PPR", ago(8))
    body = await voided_ok(client, owner, again)
    assert body["catch_ups"] == [] and body["unasked"] == []
    assert len(await catch_up_rounds(farm_id)) == 1


async def test_v16_voiding_the_catch_ups_own_dose_asks_once_with_its_stored_anchor(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "CU-OWN")
    snapshot = ago(30)
    _task, event_id = await goat_pox_round_done(client, owner, goat, snapshot)
    body = await voided_ok(client, owner, event_id)
    catch_up_id = json_int(body["catch_up_task_id"])
    dosed = await dose_through_round(client, owner, catch_up_id, "Goat Pox", farm_today())
    assert dosed.status_code == 201, dosed.text
    assert (await task_row(catch_up_id)).status == "DONE"
    second = await voided_ok(client, owner, json_int(json_objects(dosed.json())[0]["id"]))
    assert catch_up_sets(second) == [(["Goat Pox"], ["Goat Pox"], [goat])]
    (_first, again) = await catch_up_rounds(farm_id)
    assert again.title_args["herd_anchors"] == {"Goat Pox": snapshot.isoformat()}


async def test_v16_past_the_size_limit_the_rest_are_reported_over_limit(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    goats = [await adult(client, owner, f"CU-LIM-{index}") for index in range(3)]
    rows = await record_pen(
        client,
        owner,
        "FOUNDATION",
        type="VACCINE",
        disease_target="PPR",
        schedule_template_name="PPR",
        product_name="Wrong date",
        date=ago(10).isoformat(),
    )
    monkeypatch.setattr("app.services.health_void.MAX_BATCH_COUNT", 2)
    body = await voided_ok(client, owner, json_int(rows[0]["id"]), scope="entry")
    assert catch_up_sets(body) == [(["PPR"], [], goats[:2])]
    assert unasked_lines(body) == [(goats[2], "PPR", "OVER_LIMIT")]
    assert_never_silent(body, {(goat, "PPR") for goat in goats})


async def test_v16_a_sold_goat_asks_nothing_while_her_pen_mate_is_caught_up(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    sold, kept = [await adult(client, owner, tag) for tag in ("CU-SOLD", "CU-KEPT")]
    rows = await record_pen(
        client,
        owner,
        "FOUNDATION",
        type="VACCINE",
        disease_target="PPR",
        schedule_template_name="PPR",
        product_name="Wrong date",
        date=ago(10).isoformat(),
    )
    gone = await client.post(
        f"/api/animals/{sold}/status",
        json={"new_status": "SOLD", "sale_price": 9000},
        headers=owner,
    )
    assert gone.status_code == 200, gone.text
    body = await voided_ok(client, owner, json_int(rows[0]["id"]), scope="entry")
    assert catch_up_sets(body) == [(["PPR"], [], [kept])]
    assert body["unasked"] == []


async def test_v16_a_departed_goat_that_loses_its_dose_leaves_the_open_round(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    _farm, task_id, a1, _a2, event_id = await open_ppr_round(client, owner)
    sold = await client.post(
        f"/api/animals/{a1}/status", json={"new_status": "SOLD", "sale_price": 9000}, headers=owner
    )
    assert sold.status_code == 200, sold.text
    body = await voided_ok(client, owner, event_id)
    assert body["unasked"] == [] and body["catch_ups"] == []
    after = await progress(client, owner, task_id)
    assert after["remaining_units"] == 1
    target = next(row for row in after["targets"] if row["animal_id"] == a1)
    assert target["exclusion_reason"] == f"Left the herd: sold on {farm_today().isoformat()}"


async def test_v16_two_goats_with_different_anchors_get_two_catch_ups(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    first = await adult(client, owner, "AN-1")
    # Keeps the round open while the pen is recorded.
    await adult(client, owner, "AN-OTHER-PEN", bucket="RESTING")
    snapshot = ago(20)
    task_id = await declared_round(
        farm_id, title=GOAT_POX_TITLE, title_key="goat_pox_round", on=snapshot
    )
    second = await adult(client, owner, "AN-2")
    rows = await record_pen(
        client,
        owner,
        "FOUNDATION",
        type="VACCINE",
        disease_target="Goat Pox",
        schedule_template_name="Goat Pox",
        product_name="Wrong date",
        date=ago(22).isoformat(),
    )
    added = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        json={"animal_ids": [second], "reason": "Bought after the round started"},
        headers=owner,
    )
    assert added.status_code == 200, added.text
    assert set(await coverage(task_id)) == {(first, "Goat Pox"), (second, "Goat Pox")}
    await close_round(task_id)
    body = await voided_ok(client, owner, json_int(rows[0]["id"]), scope="entry")
    assert sorted(catch_up_sets(body)) == [
        (["Goat Pox"], ["Goat Pox"], [first]),
        (["Goat Pox"], ["Goat Pox"], [second]),
    ]
    anchors = sorted(
        task.title_args["herd_anchors"]["Goat Pox"] for task in await catch_up_rounds(farm_id)
    )
    assert anchors == sorted([snapshot.isoformat(), farm_today().isoformat()])


async def test_v17_a_right_dose_recorded_through_the_catch_up_with_its_true_date(
    client: httpx.AsyncClient,
) -> None:
    """V17 (R-j): a dose linked to a void catch-up is never refused as 'not
    due yet'; it closes the catch-up exactly when its rule credits it."""
    owner = await owner_with_farm(client)
    # PPR repeats every 36 months since health-07: a dose 1,200 days old is
    # past its repeat and does not close the catch-up.
    cases = [(-200, "DONE"), (-1200, "PENDING"), (0, "DONE")]
    for index, (offset, status) in enumerate(cases):
        goat, body = await lost_ppr(client, owner, f"CU-REC-{index}", age_days=1500)
        catch_up_id = json_int(body["catch_up_task_id"])
        recorded = await dose_through_round(
            client, owner, catch_up_id, "PPR", farm_today() + timedelta(days=offset)
        )
        assert recorded.status_code == 201, recorded.text
        assert (await task_row(catch_up_id)).status == status
        del goat
    # From the goat's page, with no programme chosen: closed by the credit.
    goat, body = await lost_ppr(client, owner, "CU-REC-PAGE")
    await vaccine(client, owner, goat, ago(200), target="PPR + Goat Pox")
    assert (await task_row(json_int(body["catch_up_task_id"]))).status == "DONE"


async def test_v17_the_herd_rule_credits_by_the_closed_rounds_day(
    client: httpx.AsyncClient,
) -> None:
    """The herd rule credits a dose recorded through a closed round's
    catch-up by that round's day. hfu-08 re-baseline (register Q1): by the
    reach rule, a dose whose 36-month repeat date reaches the next 15
    December round after that day less 28 days (earliest_reaching_dose_day:
    that day credits, the day before does not). Before, by the
    half-interval window: half PPR's 36-month repeat, 18 months, which
    took a dose 220 days old and not one 650 days old. A dose the catch-up
    takes must also leave her schedule owing nothing (her 36-month repeat
    still ahead). The goats are 1500 days old, so no dose here is a
    juvenile one."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    snapshot = ago(70)
    goats = [await adult(client, owner, f"HERD-REC-{index}", age_days=1500) for index in range(3)]
    wrongs = [await seed_dose(farm_id, goat, "PPR", ago(100)) for goat in goats]
    task_id = await declared_round(
        farm_id, title=PPR_TITLE, title_key="ppr_vaccination_round", on=snapshot
    )
    await close_round(task_id)
    threshold = reach_threshold("PPR", snapshot, 36)
    assert threshold is not None
    earliest = earliest_reaching_dose_day(threshold, 36)
    # The oldest dose both rules take: the closed round's reach on its day,
    # and her schedule today (its 36-month repeat still ahead).
    oldest = max(earliest, add_months(farm_today(), -36) + timedelta(days=2))
    assert oldest < snapshot
    for goat, wrong, day, status in zip(
        goats,
        wrongs,
        (oldest, earliest - timedelta(days=1), farm_today()),
        ("DONE", "PENDING", "DONE"),
        strict=True,
    ):
        body = await voided_ok(client, owner, wrong)
        assert catch_up_sets(body) == [(["PPR"], ["PPR"], [goat])]
        catch_up_id = json_int(body["catch_up_task_id"])
        recorded = await dose_through_round(client, owner, catch_up_id, "PPR", day)
        assert recorded.status_code == 201, recorded.text
        assert (await task_row(catch_up_id)).status == status, day


async def test_v18_deworming_is_never_asked_again(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "DEWORM-1")
    (event,) = await record(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": goat,
            "type": "DEWORMING",
            # medicine-register: the farm's white drench (no albendazole for
            # a female 6 months or older, H07-VALUES).
            "product_name": "Fenbendazole",
            "schedule_template_name": "Deworming",
            "date": ago(10).isoformat(),
        },
    )
    # medicine-register: the drench holds the goat from sale (CAL-BAKRID B),
    # so the owner's void lifts it on purpose.
    body = await voided_ok(client, owner, json_int(event["id"]), lift=True)
    assert body["catch_ups"] == []
    assert unasked_lines(body) == [(goat, "Deworming", "NOT_ASKED_AGAIN")]
    assert await catch_up_rounds(farm_id) == []


async def test_v18_a_voided_deworming_dose_reopens_its_open_round(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "DEWORM-R")
    await adult(client, owner, "DEWORM-R2", bucket="RESTING")
    async with get_sessionmaker()() as db:
        from app.services.health_rounds import ensure_round_snapshot

        task = Task(
            farm_id=farm_id,
            title="Deworming round (test)",
            due_date=ago(3),
            category="DEWORMING",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task, snapshot_day=ago(3))
        await db.commit()
        task_id = task.id
    previewed = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "round_component": "Deworming",
        },
        headers=owner,
    )
    (event,) = await record(
        client,
        owner,
        {
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": previewed.json()["target_animal_ids"],
            "type": "DEWORMING",
            # medicine-register: the farm's white drench (no albendazole for
            # a female 6 months or older, H07-VALUES).
            "product_name": "Fenbendazole",
            "task_id": task_id,
            "date": ago(1).isoformat(),
        },
    )
    # medicine-register: the drench holds the goat from sale (CAL-BAKRID B),
    # so the owner's void lifts it on purpose.
    body = await voided_ok(client, owner, json_int(event["id"]), lift=True)
    assert body["catch_ups"] == [] and body["unasked"] == []
    assert await coverage(task_id) == {}
    assert goat in await round_targets(task_id)


# ---------------------------------------------------------------------------
# The expense booked with the entry (V20). medicine-register: a vitamin record
# naming a product now holds the goats from sale (CAL-BAKRID B, 28 days for a
# product not on the farm's list), so these ledger entries are exams, the same
# VET spend with no hold, and the ledger stays the subject.
# ---------------------------------------------------------------------------
async def four_goat_entry(client: httpx.AsyncClient, headers: Headers) -> list[JsonObject]:
    for index in range(4):
        await adult(client, headers, f"LEDGER-{index}")
    return await record_pen(
        client, headers, "FOUNDATION", type="EXAM", product_name="B-complex", cost=400
    )


async def test_v20_voiding_one_animal_reverses_the_expense_and_books_the_rest(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    events = await four_goat_entry(client, owner)
    entry_id = json_int(events[0]["id"])
    assert all(json_int(event["entry_id"]) == entry_id for event in events)
    (original,) = await health_transactions(farm_id)
    assert float(original["amount"]) == 400.0

    body = await voided_ok(client, owner, json_int(events[1]["id"]), reason="Wrong goat")
    assert body["ledger_adjusted"] is True
    old, replacement = await health_transactions(farm_id)
    assert old["id"] == original["id"] and old["voided_at"] is not None
    assert old["void_reason"] == "Health record voided: Wrong goat"
    assert replacement["voided_at"] is None
    assert float(replacement["amount"]) == 300.0
    assert replacement["correction_of_id"] == original["id"]
    assert replacement["source_id"] == entry_id
    assert replacement["notes"] == "B-complex for 3 animals"
    previewed = json_object((await preview(client, owner, json_int(events[2]["id"]))).json())
    assert previewed["entry_live_count"] == 3

    body = await voided_ok(client, owner, json_int(events[2]["id"]), scope="entry")
    assert sorted(json_int(row["id"]) for row in body["voided"]) == sorted(
        json_int(event["id"]) for event in (events[0], events[2], events[3])
    )
    assert body["ledger_adjusted"] is True
    assert [row for row in await health_transactions(farm_id) if row["voided_at"] is None] == []


async def test_v20_uneven_paise_and_the_last_animal_carry_the_exact_rest(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goats = [await adult(client, owner, f"PAISE-{index}") for index in range(3)]
    events = await record_pen(
        client, owner, "FOUNDATION", type="EXAM", product_name="Liver tonic", cost=100
    )
    costs = {json_int(event["animal_id"]): float(event["cost"]) for event in events}
    assert sorted(costs.values()) == [33.33, 33.33, 33.34]
    first = next(event for event in events if json_int(event["animal_id"]) == goats[0])
    await voided_ok(client, owner, json_int(first["id"]))
    (active,) = [row for row in await health_transactions(farm_id) if row["voided_at"] is None]
    assert float(active["amount"]) == pytest.approx(100 - costs[goats[0]])
    second = next(event for event in events if json_int(event["animal_id"]) == goats[1])
    await voided_ok(client, owner, json_int(second["id"]))
    (active,) = [row for row in await health_transactions(farm_id) if row["voided_at"] is None]
    assert float(active["amount"]) == pytest.approx(costs[goats[2]])
    assert active["related_animal_id"] == goats[2]
    assert active["notes"] == "Liver tonic for 1 animal"


async def legacy_entry(
    farm_id: int, animal_ids: list[int], costs: list[str], amount: str
) -> list[int]:
    """Records stored before entries existed (entry_id NULL) and their
    expense row: what the migration could not group."""
    async with get_sessionmaker()() as db:
        events = [
            HealthEvent(
                farm_id=farm_id,
                animal_id=animal_id,
                date=ago(3),
                type="EXAM",
                product_name="Old tonic",
                cost=cost,
            )
            for animal_id, cost in zip(animal_ids, costs, strict=True)
        ]
        db.add_all(events)
        await db.flush()
        db.add(
            Transaction(
                farm_id=farm_id,
                date=ago(3),
                type="EXPENSE",
                category="VET",
                amount=amount,
                notes="Old tonic",
                source_type="HEALTH_EVENT",
                source_id=events[0].id,
            )
        )
        await db.commit()
        return [event.id for event in events]


async def test_v20_a_legacy_or_unproven_entry_leaves_the_ledger_unchanged(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goats = [await adult(client, owner, f"LEG-{index}") for index in range(2)]
    ids = await legacy_entry(farm_id, goats, ["50.00", "50.00"], "100.00")
    whole = await void(client, owner, ids[0], scope="entry")
    assert whole.status_code == 422, whole.text
    assert whole.json()["detail"] == ENTRY_UNAVAILABLE
    body = await voided_ok(client, owner, ids[0])
    assert body["ledger_adjusted"] is False
    (unchanged,) = await health_transactions(farm_id)
    assert unchanged["voided_at"] is None and float(unchanged["amount"]) == 100.0
    # An entry whose costs do not add up to its row (another submission
    # interleaved): left alone too.
    events = await four_goat_entry(client, owner)
    async with get_sessionmaker()() as db:
        await db.execute(
            text(
                "UPDATE transactions SET amount = amount + 1 WHERE source_type = 'HEALTH_EVENT' "
                "AND source_id = :s"
            ),
            {"s": json_int(events[0]["id"])},
        )
        await db.commit()
    body = await voided_ok(client, owner, json_int(events[0]["id"]))
    assert body["ledger_adjusted"] is False


async def test_v20_a_note_corrected_expense_is_still_reversed(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    events = await four_goat_entry(client, owner)
    (original,) = await health_transactions(farm_id)
    corrected = await client.post(
        f"/api/finance/transactions/{original['id']}/correct",
        json={
            "date": ago(0).isoformat(),
            "type": "EXPENSE",
            "category": "VET",
            "amount": 400,
            "notes": "Vitamin round, March",
            "reason": "Clearer note",
        },
        headers=owner,
    )
    assert corrected.status_code == 201, corrected.text
    body = await voided_ok(client, owner, json_int(events[0]["id"]))
    assert body["ledger_adjusted"] is True
    (active,) = [row for row in await health_transactions(farm_id) if row["voided_at"] is None]
    assert float(active["amount"]) == 300.0


async def test_v20_a_255_character_reason_fits_the_ledger(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    events = await four_goat_entry(client, owner)
    reason = "x" * 255
    await voided_ok(client, owner, json_int(events[0]["id"]), reason=reason)
    old = (await health_transactions(farm_id))[0]
    assert len(old["void_reason"]) == 255
    assert await event_column(json_int(events[0]["id"]), "void_reason") == reason


# ---------------------------------------------------------------------------
# Who may void, and idempotency (V21)
# ---------------------------------------------------------------------------
async def vet_entry(client: httpx.AsyncClient, owner: Headers) -> tuple[Headers, int, int]:
    vet = await worker_headers(client, owner, "VET", "void-vet@farm.in")
    goat = await adult(client, owner, "AUTH-1")
    event_id = await dose(client, vet, goat, "PPR", farm_today())
    return vet, goat, event_id


async def withdrawal_on(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, *, until: int = 10, on: int = 0
) -> int:
    (event,) = await record(
        client,
        headers,
        {
            "scope": "animal",
            "animal_id": animal_id,
            "type": "TREATMENT",
            "product_name": "Oxytetracycline LA",
            "date": ago(on).isoformat(),
            "withdrawal_until": (farm_today() + timedelta(days=until)).isoformat(),
            # medicine-register: the hold is typed shorter than the goat
            # table's 28 days on purpose (these tests are about a hold that
            # runs through today or ended), so it carries the vet's authority.
            "withdrawal_authority": "Dr Rao, test prescription",
            # medicine-fu-01 (pa-22): the antibiotic's prescription.
            "vet_name": "Dr Rao",
            "prescription_ref": "test prescription",
        },
    )
    return json_int(event["id"])


async def test_v21_the_creator_voids_their_own_record_the_same_farm_day(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    vet, _goat, event_id = await vet_entry(client, owner)
    await voided_ok(client, vet, event_id, ask_again=False)


async def test_v21_the_creator_cannot_void_it_the_next_day_but_the_owner_can(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    vet, _goat, event_id = await vet_entry(client, owner)
    await backdate_entry([event_id], 1)
    refused = await void(client, vet, event_id)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == OWNER_ONLY
    await backdate_entry([event_id], 30)
    await voided_ok(client, owner, event_id, ask_again=False)


async def test_v21_the_creator_cannot_void_a_withdrawal_or_a_suspicion(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    vet = await worker_headers(client, owner, "VET", "void-vet@farm.in")
    goat = await adult(client, owner, "AUTH-W")
    held = await withdrawal_on(client, vet, goat)
    refused = await void(client, vet, held, lift=True)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == OWNER_ONLY
    (suspected,) = await record(
        client,
        vet,
        {
            "scope": "animal",
            "animal_id": goat,
            "type": "EXAM",
            "disease_target": "PPR",
            "suspected_scheduled_disease": True,
        },
    )
    refused = await void(client, vet, json_int(suspected["id"]))
    assert refused.status_code == 403, refused.text


async def test_v21_another_health_worker_and_a_worker_without_health_manage_are_refused(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    _vet, _goat, event_id = await vet_entry(client, owner)
    manager = await worker_headers(client, owner, "MANAGER", "void-manager@farm.in")
    refused = await void(client, manager, event_id)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == OWNER_ONLY
    feeder = await worker_headers(client, owner, "FEEDER", "void-feeder@farm.in")
    denied = await void(client, feeder, event_id)
    assert denied.status_code == 403, denied.text
    assert await event_column(event_id, "voided_at") is None


async def test_v21_the_creator_may_void_a_whole_same_day_pen_entry(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    vet = await worker_headers(client, owner, "VET", "void-vet@farm.in")
    for index in range(2):
        await adult(client, owner, f"PEN-VET-{index}")
    rows = await record_pen(client, vet, "FOUNDATION", type="EXAM", product_name="Tonic")
    body = await voided_ok(client, vet, json_int(rows[1]["id"]), scope="entry")
    assert len(body["voided"]) == 2


async def test_v21_a_second_void_conflicts_another_farm_gets_404_and_a_replay_repeats(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "TWICE-1")
    event_id = await seed_dose(farm_id, goat, "PPR", ago(10))
    first = await void(client, owner, event_id, key="void-health-1")
    assert first.status_code == 200, first.text
    assert first.json()["catch_up_task_id"] is not None
    replay = await void(client, owner, event_id, key="void-health-1")
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert replay.json() == first.json()
    assert len(await catch_up_rounds(farm_id)) == 1
    reused = await void(client, owner, event_id, key="void-health-1", reason="Another reason")
    assert reused.status_code in (409, 422), reused.text
    again = await void(client, owner, event_id)
    assert again.status_code == 409, again.text
    assert again.json()["code"] == "LIFECYCLE_CONFLICT"
    assert again.json()["detail"] == ALREADY_VOIDED

    other_goat = await adult(client, owner, "TWICE-2")
    other_event = await dose(client, owner, other_goat, "PPR", farm_today())
    stranger = await owner_with_farm(client, email="void-other@farm.in", farm_name="Other")
    for event in (other_event, 999_999, 2**40):
        missing = await void(client, stranger, event)
        assert missing.status_code == 404, missing.text
    assert await event_column(other_event, "voided_at") is None


async def test_v21_voiding_requires_an_idempotency_key(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests import conftest

    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "KEY-1")
    event_id = await dose(client, owner, goat, "PPR", farm_today())
    monkeypatch.setattr(conftest, "IDEMPOTENCY_REQUIRED_PATHS", set())
    keyless = await client.post(
        f"/api/health/events/{event_id}/void", json={"reason": "Wrong goat"}, headers=owner
    )
    assert keyless.status_code == 422, keyless.text
    assert await event_column(event_id, "voided_at") is None


@pytest.mark.parametrize("reason", ["", "   ", "x" * 256])
async def test_v21_the_reason_is_required_and_bounded(
    client: httpx.AsyncClient, reason: str
) -> None:
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "REASON-1")
    event_id = await dose(client, owner, goat, "PPR", farm_today())
    refused = await void(client, owner, event_id, reason=reason)
    assert refused.status_code == 422, refused.text
    assert await event_column(event_id, "voided_at") is None


# ---------------------------------------------------------------------------
# Concurrency (V22)
# ---------------------------------------------------------------------------
async def test_v22_two_voids_of_one_entry_at_once_leave_one_correct_row(
    client: httpx.AsyncClient,
) -> None:
    import asyncio

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    events = await four_goat_entry(client, owner)
    first, second = await asyncio.gather(
        void(client, owner, json_int(events[0]["id"])),
        void(client, owner, json_int(events[1]["id"])),
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    (active,) = [row for row in await health_transactions(farm_id) if row["voided_at"] is None]
    assert float(active["amount"]) == 200.0


async def test_v22_a_void_racing_a_fresh_dose_keeps_the_goat_covered(
    client: httpx.AsyncClient,
) -> None:
    import asyncio

    owner = await owner_with_farm(client)
    _farm, task_id, a1, _a2, event_id = await open_ppr_round(client, owner)
    voided, fresh = await asyncio.gather(
        void(client, owner, event_id),
        client.post(
            "/api/health/events",
            json={
                "scope": "animal",
                "animal_id": a1,
                "type": "VACCINE",
                "disease_target": "PPR",
                "schedule_template_name": "PPR",
                "product_name": "Fresh",
                "date": farm_today().isoformat(),
            },
            headers=owner,
        ),
    )
    assert voided.status_code == 200, voided.text
    assert fresh.status_code == 201, fresh.text
    assert (a1, "PPR") in await coverage(task_id)


# ---------------------------------------------------------------------------
# The preview is the void, rolled back (V23)
# ---------------------------------------------------------------------------
def outcome_of(body: JsonObject) -> tuple[Any, ...]:
    return (
        sorted(
            (tuple(row["components"]), tuple(row["herd_components"]), tuple(row["animal_ids"]))
            for row in body["catch_ups"]
        ),
        unasked_lines(body),
        sorted(json_int(row["task_id"]) for row in body["vet_checks_closed"]),
        sorted(body["restriction_kept_animal_ids"]),
        body["ledger_adjusted"],
    )


async def state_of(farm_id: int) -> tuple[Any, ...]:
    async with get_sessionmaker()() as db:
        tasks = (
            await db.execute(
                text("SELECT id, status FROM tasks WHERE farm_id = :f ORDER BY id"), {"f": farm_id}
            )
        ).all()
        voids = (
            await db.execute(
                text(
                    "SELECT count(*) FROM health_events "
                    "WHERE farm_id = :f AND voided_at IS NOT NULL"
                ),
                {"f": farm_id},
            )
        ).scalar_one()
        cover = (
            await db.execute(
                text(
                    "SELECT task_id, animal_id, component, health_event_id "
                    "FROM health_round_coverage WHERE farm_id = :f ORDER BY 1, 2, 3"
                ),
                {"f": farm_id},
            )
        ).all()
        ledger = (
            await db.execute(
                text("SELECT id, voided_at FROM transactions WHERE farm_id = :f ORDER BY id"),
                {"f": farm_id},
            )
        ).all()
        args = (
            await db.execute(
                text("SELECT id, title_args::text FROM tasks WHERE farm_id = :f ORDER BY id"),
                {"f": farm_id},
            )
        ).all()
    return (tuple(tasks), voids, tuple(cover), tuple(ledger), tuple(args))


async def test_v23_the_preview_says_what_the_void_does_and_keeps_nothing(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    # A closed round's lost dose (herd rule), an unlinked combined record
    # with a label, and a quarantine arrival's non-protocol half.
    goat = await adult(client, owner, "PREV-1")
    _task, pox = await goat_pox_round_done(client, owner, goat, ago(30))
    combo_goat = await adult(client, owner, "PREV-2")
    combo = await vaccine(client, owner, combo_goat, ago(10), target="PPR + Rabies")
    batch_id = await purchase_batch(client, owner, ago(3), count=1)
    (arrival,) = await batch_animals(batch_id)
    arrival_et_hs = await vaccine(client, owner, arrival, ago(1), target="ET + HS")
    for event_id in (pox, combo, arrival_et_hs):
        before = await state_of(farm_id)
        previewed = await preview(client, owner, event_id)
        assert previewed.status_code == 200, previewed.text
        assert await state_of(farm_id) == before
        body = await voided_ok(client, owner, event_id)
        assert outcome_of(json_object(previewed.json())) == outcome_of(body)
        again = await preview(client, owner, event_id)
        assert again.status_code == 409, again.text
        assert again.json()["detail"] == ALREADY_VOIDED


async def test_v23_the_preview_refuses_as_the_void_does_and_reports_the_withdrawal(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    vet, goat, event_id = await vet_entry(client, owner)
    await backdate_entry([event_id], 1)
    refused = await preview(client, vet, event_id)
    assert refused.status_code == 403, refused.text
    held = await withdrawal_on(client, owner, goat, until=10)
    previewed = json_object((await preview(client, owner, held)).json())
    assert previewed["withdrawal_until"] == (farm_today() + timedelta(days=10)).isoformat()
    assert previewed["target_count"] == 1


# ---------------------------------------------------------------------------
# One combined vial for an ET catch-up (V27, critique #3; health-07)
# ---------------------------------------------------------------------------
async def test_v27_an_et_tt_entrys_catch_up_asks_et_and_takes_the_combined_vial(
    client: httpx.AsyncClient,
) -> None:
    """Since health-07 tetanus is TRIGGERED (register H07-TIERS), so a voided
    'ET + TT' entry's catch-up asks ET alone and offers no combined target
    (before health-07 it asked both, with the combined vial as one target). A
    combined vial given through it is the ET dose: it covers ET, and the
    goat's schedule reads it as ET and TT."""
    owner = await owner_with_farm(client)
    goats = [await adult(client, owner, f"COMBINED-{index}") for index in range(2)]
    rows = await record_pen(
        client,
        owner,
        "FOUNDATION",
        type="VACCINE",
        disease_target="ET + TT",
        product_name="Wrong date",
        date=ago(30).isoformat(),
        et_repeat_acknowledged=True,
    )
    body = await voided_ok(client, owner, json_int(rows[0]["id"]), scope="entry")
    assert catch_up_sets(body) == [([ET], [], goats)]
    assert body["unasked"] == []
    catch_up_id = json_int(body["catch_up_task_id"])
    read = await progress(client, owner, catch_up_id)
    assert read["combined_targets"] == []
    assert read["quarantine_animals"] == 0 and read["young_stock_animals"] == 0
    assert read["quarantine_joins_on_release"] is False

    # The first goat is given ET alone through the round, the second the
    # combined vial.
    et_only = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": catch_up_id,
            "round_component": ET,
        },
        headers=owner,
    )
    assert et_only.json()["target_animal_ids"] == goats
    await record(
        client,
        owner,
        {
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": [goats[0]],
            "type": "VACCINE",
            "disease_target": ET,
            "schedule_template_name": ET,
            "product_name": "ET vial",
            "task_id": catch_up_id,
        },
    )
    partly = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": goats,
            "type": "VACCINE",
            "disease_target": ET_TT,
            "schedule_template_name": ET,
            "product_name": "Combined vial",
            "task_id": catch_up_id,
        },
        headers=owner,
    )
    assert partly.status_code == 409, partly.text
    await record(
        client,
        owner,
        {
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": [goats[1]],
            "type": "VACCINE",
            "disease_target": ET_TT,
            "schedule_template_name": ET,
            "product_name": "Combined vial",
            "task_id": catch_up_id,
        },
    )
    assert set(await coverage(catch_up_id)) == {(goats[0], ET), (goats[1], ET)}
    assert (await task_row(catch_up_id)).status == "DONE"
    assert (await schedule_row(client, owner, goats[1], TT))["status"] == "DONE"
    assert (await schedule_row(client, owner, goats[1], ET))["status"] == "DONE"
    # The first goat's only tetanus record was voided: not needed until a
    # wound, surgery or a hard kidding asks it.
    assert (await schedule_row(client, owner, goats[0], TT))["status"] == "NOT_APPLICABLE"


async def test_v27_a_combined_target_on_a_round_without_tt_is_refused(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await adult(client, owner, "NO-TT")
    task_id = await declared_round(
        farm_id, title=ET_HS_TITLE, title_key="et_hs_premonsoon_round", on=farm_today()
    )
    refused = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "round_component": ET_TT,
        },
        headers=owner,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == "Select a required round component"
    assert (await progress(client, owner, task_id))["combined_targets"] == []


# ---------------------------------------------------------------------------
# Every reader ignores a voided row (R01-R13)
# ---------------------------------------------------------------------------
async def test_r01_the_schedule_and_new_rounds_ignore_voided_doses(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    only = await adult(client, owner, "R01-ONLY")
    only_dose = await seed_dose(farm_id, only, "PPR", ago(10))
    assert (await schedule_row(client, owner, only, "PPR"))["status"] == "DONE"
    await voided_ok(client, owner, only_dose, ask_again=False)
    row = await schedule_row(client, owner, only, "PPR")
    assert row["status"] != "DONE" and row["last_done"] is None
    # A voided LATER copy never hides the live earlier dose; a voided PRIOR
    # dose never primes a lone booster-programme dose.
    later = await adult(client, owner, "R01-LATER")
    earlier_live = await seed_dose(farm_id, later, "PPR", ago(60))
    later_wrong = await seed_dose(farm_id, later, "PPR", ago(10))
    await voided_ok(client, owner, later_wrong, ask_again=False)
    prior = await adult(client, owner, "R01-PRIOR")
    prior_wrong = await seed_dose(farm_id, prior, "FMD", ago(60))
    await seed_dose(farm_id, prior, "FMD", ago(40))
    await voided_ok(client, owner, prior_wrong, ask_again=False)
    ppr_round = await declared_round(
        farm_id, title=PPR_TITLE, title_key="ppr_vaccination_round", on=farm_today()
    )
    assert await coverage(ppr_round) == {(later, "PPR"): earlier_live}
    fmd_round = await declared_round(
        farm_id,
        title=FMD_ROUND_TITLE,
        title_key="fmd_vaccination_round",
        on=farm_today(),
        title_args=FMD_TITLE_ARGS | {"due_date": farm_today().isoformat()},
    )
    assert (prior, "FMD") not in await coverage(fmd_round)
    # Recording after a void credits the new dose.
    fresh = await dose(client, owner, only, "PPR", farm_today())
    assert (await coverage(ppr_round))[(only, "PPR")] == fresh


async def test_r02_a_kid_left_with_one_fmd_dose_joins_the_next_booster_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R02 (spec 3, scenario 2)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    kid = json_int((await make_kid(client, owner, "KID-1", sex="F", born=date(2025, 7, 26)))["id"])
    for name in ("PPR", "Goat Pox"):
        await seed_dose(farm_id, kid, name, date(2025, 12, 1))
    first_fmd = await seed_dose(farm_id, kid, "FMD", date(2025, 12, 1))
    await seed_dose(farm_id, kid, "FMD", date(2025, 12, 1))
    await voided_ok(client, owner, first_fmd, ask_again=False)
    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await run_ensure(farm_id)
    fmd = [
        task
        for task in await young_stock_rounds(farm_id, BOOSTER)
        if components_of(task) == ["FMD"]
    ]
    assert len(fmd) == 1
    assert await round_targets(fmd[0].id) == [kid]


async def test_r02_lacks_valid_dose_ignores_a_voided_dose(client: httpx.AsyncClient) -> None:
    from app.models import Animal
    from app.services.young_stock import lacks_valid_dose, load_course, with_early_courses

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    # FMD is first given at 4 months since health-07: the dose at about 4
    # months 1 week is valid.
    kid = json_int((await make_kid(client, owner, "LACKS-1", sex="F", born=ago(150)))["id"])
    fmd = await seed_dose(farm_id, kid, "FMD", ago(20))

    async def lacks() -> bool:
        async with get_sessionmaker()() as db:
            course = await with_early_courses(db, farm_id, await load_course(db))
            programme = next(p for p in course if p.name == "FMD")
            return bool(
                (
                    await db.execute(
                        select(lacks_valid_dose(programme, farm_today())).where(Animal.id == kid)
                    )
                ).scalar_one()
            )

    assert await lacks() is False
    await voided_ok(client, owner, fmd, ask_again=False)
    assert await lacks() is True


async def test_r03_voiding_a_withdrawal_needs_the_acknowledgement_then_frees_the_sale(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "WD-1")
    pen_mate = await adult(client, owner, "WD-2")
    rows = await record_pen(
        client,
        owner,
        "FOUNDATION",
        type="TREATMENT",
        product_name="Oxytetracycline LA",
        withdrawal_until=(farm_today() + timedelta(days=10)).isoformat(),
        # medicine-register: shorter than the goat table's 28 days, on the
        # vet's authority (the subject is the void's acknowledgement).
        withdrawal_authority="Dr Rao, test prescription",
        # medicine-fu-01 (pa-22): the antibiotic's prescription.
        vet_name="Dr Rao",
        prescription_ref="test prescription",
    )
    event_id = next(json_int(row["id"]) for row in rows if json_int(row["animal_id"]) == goat)
    blocked = await client.post(
        f"/api/animals/{goat}/status",
        json={"new_status": "SOLD", "sale_price": 9000},
        headers=owner,
    )
    assert blocked.status_code == 409, blocked.text
    refused = await void(client, owner, event_id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == WITHDRAWAL_ACK
    assert await event_column(event_id, "voided_at") is None
    await voided_ok(client, owner, event_id, lift=True)
    sold = await client.post(
        f"/api/animals/{goat}/status",
        json={"new_status": "SOLD", "sale_price": 9000},
        headers=owner,
    )
    assert sold.status_code == 200, sold.text
    # Only that goat was freed: her pen-mate's withdrawal stands.
    still = await client.post(
        f"/api/animals/{pen_mate}/status",
        json={"new_status": "CULLED"},
        headers=owner,
    )
    assert still.status_code == 409, still.text
    # The finance sale path reads the same guard.
    async with get_sessionmaker()() as db:
        sale_id = (
            await db.execute(
                text(
                    "SELECT id FROM transactions WHERE source_type = 'ANIMAL_SALE' "
                    "AND source_id = :a AND voided_at IS NULL"
                ),
                {"a": goat},
            )
        ).scalar_one()
    corrected = await client.post(
        f"/api/finance/transactions/{sale_id}/correct",
        json={
            "date": ago(1).isoformat(),
            "type": "INCOME",
            "category": "ANIMAL_SALE",
            "amount": 9000,
            "reason": "Sold the day before",
        },
        headers=owner,
    )
    assert corrected.status_code == 201, corrected.text


async def test_r03_a_withdrawal_that_ended_yesterday_needs_no_confirmation(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "WD-OLD")
    held = await withdrawal_on(client, owner, goat, until=-1, on=10)
    await voided_ok(client, owner, held)


async def test_r03_the_dashboard_suggests_the_market_male_again_after_the_void(
    client: httpx.AsyncClient,
) -> None:
    from app.services.dashboard import ready_to_move_suggestions

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    male = json_int((await make_kid(client, owner, "MKT-1", sex="M", born=ago(275)))["id"])
    weighed = await client.post(
        f"/api/animals/{male}/weight", json={"weight_kg": 27.0}, headers=owner
    )
    assert weighed.status_code == 201, weighed.text

    async def suggested() -> set[int]:
        async with get_sessionmaker()() as db:
            farm = await db.get(Farm, farm_id)
            assert farm is not None
            rows, _total = await ready_to_move_suggestions(
                db, farm, limit=50, include_breeding=True
            )
        return {int(row["animal"]["id"]) for row in rows if row["to"] == "SELL"}

    assert male in await suggested()
    event_id = await withdrawal_on(client, owner, male)
    assert male not in await suggested()
    await voided_ok(client, owner, event_id, lift=True)
    assert male in await suggested()


async def test_r04_a_status_date_before_a_voided_events_date_is_accepted(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "CHRONO-1")
    event_id = await dose(client, owner, goat, "PPR", ago(2))
    early = ago(5).isoformat()
    refused = await client.post(
        f"/api/animals/{goat}/status", json={"new_status": "DEAD", "date": early}, headers=owner
    )
    assert refused.status_code == 422, refused.text
    await voided_ok(client, owner, event_id, ask_again=False)
    died = await client.post(
        f"/api/animals/{goat}/status", json={"new_status": "DEAD", "date": early}, headers=owner
    )
    assert died.status_code == 200, died.text


async def test_r05_r06_pen_set_reviews_and_writers_ignore_voided_doses(
    client: httpx.AsyncClient,
) -> None:
    """R05 (hfu-10) and R06 (health-fu-02)."""
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "PEN-REP")
    product = "Ivermectin"
    review = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "repeat_check": {
            "type": "TREATMENT",
            "date": farm_today().isoformat(),
            "product_name": product,
        },
    }
    (today_row,) = await record(
        client,
        owner,
        {
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": [goat],
            "type": "TREATMENT",
            "product_name": product,
        },
    )
    (earlier,) = await record(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": goat,
            "type": "TREATMENT",
            "product_name": product,
            "date": ago(3).isoformat(),
        },
    )
    (other,) = await record(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": goat,
            "type": "TREATMENT",
            "product_name": "Meloxicam",
            # medicine-fu-01 (pa-22): a pain and fever medicine's prescription.
            "vet_name": "Dr Rao",
            "prescription_ref": "Rx 1",
        },
    )
    listed = await client.post("/api/health/events/preview", json=review, headers=owner)
    assert listed.json()["target_animal_ids"] == []
    for row in (today_row, earlier, other):
        # medicine-register: each treatment names a medicine and holds the
        # goat from sale, so the owner's void lifts it on purpose.
        await voided_ok(client, owner, json_int(row["id"]), lift=True)
    listed = await client.post("/api/health/events/preview", json=review, headers=owner)
    assert listed.status_code == 200, listed.text
    assert listed.json()["target_animal_ids"] == [goat]
    assert listed.json()["recent_doses"] == []
    assert listed.json()["same_day_other_products"] == []
    await record(
        client,
        owner,
        {
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": [goat],
            "type": "TREATMENT",
            "product_name": product,
        },
    )


async def test_r07_r13_a_voided_et_dose_frees_the_et_guards_and_closes_the_vet_check(
    client: httpx.AsyncClient,
) -> None:
    """R07 (health-fu-03 readers) and R13 (critique #6)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe = await adult(client, owner, "ET-DOE")
    async with get_sessionmaker()() as db:
        duty = Task(
            farm_id=farm_id,
            title="Pre-kidding ET+TT vaccine: ET-DOE",
            due_date=farm_today() + timedelta(days=5),
            category="VACCINE",
            status="PENDING",
            animal_id=doe,
            title_key="pre_kidding_vaccine",
            title_args={"tag": "ET-DOE"},
            auto_generated=True,
        )
        db.add(duty)
        await db.commit()
        duty_id = duty.id
    await seed_dose(farm_id, doe, ET, ago(10))
    (wrong,) = await record(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": doe,
            "type": "VACCINE",
            "disease_target": ET,
            "schedule_template_name": ET,
            "product_name": "ET vial",
            "date": ago(3).isoformat(),
            "et_repeat_already_given": True,
        },
    )
    assert (await task_row(duty_id)).title_args.get("recent_et_dose") == ago(3).isoformat()
    vet_check = next(
        task for task in await farm_tasks(farm_id) if task.title_key == "et_repeat_vet_check"
    )
    previewed = json_object((await preview(client, owner, json_int(wrong["id"]))).json())
    assert [row["task_id"] for row in previewed["vet_checks_closed"]] == [vet_check.id]
    assert (await task_row(vet_check.id)).status == "PENDING"

    body = await voided_ok(client, owner, json_int(wrong["id"]))
    assert [row["task_id"] for row in body["vet_checks_closed"]] == [vet_check.id]
    closed = await task_row(vet_check.id)
    assert closed.status == "SKIPPED"
    assert closed.skip_reason == "One of the two ET doses this check names was voided"
    assert closed.skipped_by_id is not None
    # The clause named the voided dose; the remaining ET dose is outside the
    # 14 days around the duty's date, so nothing is named now.
    assert "recent_et_dose" not in (await task_row(duty_id)).title_args
    check = await client.get(
        "/api/health/events/et-repeat-check",
        params={"animal_id": doe, "schedule_template_name": ET},
        headers=owner,
    )
    assert [row["date"] for row in check.json()["recent_et_doses"]] == [ago(10).isoformat()]


async def test_r13_a_live_same_day_twin_keeps_the_vet_check(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe = await adult(client, owner, "ET-TWIN")
    await seed_dose(farm_id, doe, ET, ago(10))
    payload = {
        "scope": "animal",
        "animal_id": doe,
        "type": "VACCINE",
        "disease_target": ET,
        "schedule_template_name": ET,
        "product_name": "ET vial",
        "date": ago(3).isoformat(),
        "et_repeat_already_given": True,
    }
    (first,) = await record(client, owner, payload)
    await record(client, owner, payload)
    body = await voided_ok(client, owner, json_int(first["id"]))
    assert body["vet_checks_closed"] == []
    statuses = {
        task.status for task in await farm_tasks(farm_id) if task.title_key == "et_repeat_vet_check"
    }
    assert statuses == {"PENDING"}


async def test_r08_a_voided_herd_dose_puts_the_arrival_back_on_her_batch_duty(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    # quarantine-v2 round A, repair 1 re-baseline (S1, S2): bought 10 days
    # ago, so today is the PPR step's day 11, a week after the day-4 drench.
    batch_id = await purchase_batch(client, owner, ago(10), count=2)
    arrivals = await batch_animals(batch_id)
    await seed_quarantine_drench(batch_id)
    given = await seed_dose(farm_id, arrivals[0], "PPR", ago(1))
    duty = await batch_duty(farm_id, batch_id, "quarantine_ppr_vaccine")
    assert duty.due_date == ago(0)

    async def reviewed() -> list[int]:
        review = await client.post(
            "/api/health/events/preview",
            json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": duty.id},
            headers=owner,
        )
        assert review.status_code == 200, review.text
        return list(review.json()["target_animal_ids"])

    assert await reviewed() == [arrivals[1]]
    await voided_ok(client, owner, given)
    assert await reviewed() == arrivals


async def test_r09_a_voided_suspicion_dates_its_hold_from_when_it_was_keyed_in(
    client: httpx.AsyncClient,
) -> None:
    from app.models import Animal
    from app.services.breeding import _uncleared_hold_began_after_sql

    owner = await owner_with_farm(client)
    bucks = [
        await adult(client, owner, f"BUCK-{index}", sex="M", bucket="BREEDING")
        for index in range(2)
    ]
    events = []
    for buck in bucks:
        (event,) = await record(
            client,
            owner,
            {
                "scope": "animal",
                "animal_id": buck,
                "type": "EXAM",
                "disease_target": "PPR",
                "suspected_scheduled_disease": True,
                "date": ago(10).isoformat(),
            },
        )
        events.append(json_int(event["id"]))
    await voided_ok(client, owner, events[0])

    async def began_after(buck: int) -> bool:
        async with get_sessionmaker()() as db:
            return bool(
                (
                    await db.execute(
                        select(_uncleared_hold_began_after_sql(ago(5), "Asia/Kolkata")).where(
                            Animal.id == buck
                        )
                    )
                ).scalar_one()
            )

    # The voided suspicion's episode began when it was keyed in (today).
    assert await began_after(bucks[0]) is True
    # A live suspicion dated before the service still holds it.
    assert await began_after(bucks[1]) is False


async def test_r10_the_gap_report_no_longer_lists_a_voided_lone_dose(
    client: httpx.AsyncClient,
) -> None:
    from .test_hfu_06_vaccination_gap_report import FARM_DAY, _farm, _load, _report

    script = _load()
    headers, farm_id = await _farm(client)
    # hfu-08 re-baseline (register Q2: the 240-day catch-up): born
    # 2025-09-01 and dosed 2025-12-10, so the booster date (2026-01-07) is
    # before November's window (from 2026-03-06); before, born 2026-01-01
    # and dosed 2026-04-10.
    kid = json_int(
        (await make_kid(client, headers, "GAP-OLD", sex="M", born=date(2025, 9, 1)))["id"]
    )
    # A lone ET dose (Goat Pox has no booster since health-07).
    lone = await seed_dose(farm_id, kid, ET, date(2025, 12, 10))
    gaps, _printed = await _report(script, farm_id, as_of=FARM_DAY)
    assert kid in {item.animal_id for item in gaps.past_boosters}
    await voided_ok(client, headers, lone, ask_again=False)
    gaps, _printed = await _report(script, farm_id, as_of=FARM_DAY)
    assert kid not in {item.animal_id for item in gaps.past_boosters}


async def test_r12_voiding_a_suspicion_keeps_the_movement_restriction(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "SUSP-1")
    (event,) = await record(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": goat,
            "type": "EXAM",
            "disease_target": "PPR",
            "suspected_scheduled_disease": True,
            "authority_notified_at": farm_today().isoformat(),
        },
    )
    event_id = json_int(event["id"])
    history = await client.get(f"/api/health/restrictions/{goat}", headers=owner)
    version = history.json()["restriction_version"]
    body = await voided_ok(client, owner, event_id)
    assert body["restriction_kept_animal_ids"] == [goat]
    history = await client.get(f"/api/health/restrictions/{goat}", headers=owner)
    assert history.json()["active"] is True
    assert history.json()["restriction_version"] == version
    assert [action["action"] for action in history.json()["actions"]] == ["PLACED"]
    assert history.json()["actions"][0]["health_event_id"] == event_id
    cleared = await client.post(
        f"/api/health/restrictions/{goat}/clear",
        json={"clearance_reference": "Vet note 12", "expected_restriction_version": version},
        headers=owner,
    )
    assert cleared.status_code == 204, cleared.text
    async with get_sessionmaker()() as db:
        notified = (
            await db.execute(
                text("SELECT authority_notified_at FROM animals WHERE id = :a"), {"a": goat}
            )
        ).scalar_one()
    assert notified is None
    # An already-cleared restriction is not reported as kept.
    other = await adult(client, owner, "SUSP-2")
    (suspected,) = await record(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": other,
            "type": "EXAM",
            "disease_target": "PPR",
            "suspected_scheduled_disease": True,
        },
    )
    version = (await client.get(f"/api/health/restrictions/{other}", headers=owner)).json()[
        "restriction_version"
    ]
    vet = await worker_headers(client, owner, "VET", "void-clear@farm.in")
    cleared = await client.post(
        f"/api/health/restrictions/{other}/clear",
        json={"clearance_reference": "Vet note 13", "expected_restriction_version": version},
        headers=vet,
    )
    assert cleared.status_code == 204, cleared.text
    body = await voided_ok(client, owner, json_int(suspected["id"]))
    assert body["restriction_kept_animal_ids"] == []


# ---------------------------------------------------------------------------
# The schema, the database guards and the migration (M01, M02)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "assignment",
    [
        "voided_at = timezone('UTC', now())",
        "voided_at = timezone('UTC', now()), void_reason = '   '",
        "void_reason = 'stray reason'",
    ],
)
async def test_m02_the_check_rejects_a_half_written_void(
    client: httpx.AsyncClient, assignment: str
) -> None:
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "CHECK-1")
    event_id = await dose(client, owner, goat, "PPR", farm_today())
    async with get_sessionmaker()() as db:
        with pytest.raises(IntegrityError) as raised:
            await db.execute(
                text(f"UPDATE health_events SET {assignment} WHERE id = :id"), {"id": event_id}
            )
        assert "ck_health_events_void_state" in str(raised.value)
        await db.rollback()


@pytest.mark.parametrize(
    "assignment",
    [
        "voided_at = NULL, voided_by_id = NULL, void_reason = NULL",
        "void_reason = 'Another reason'",
        "entry_id = NULL",
    ],
    ids=["un-void", "re-void", "move-entry"],
)
async def test_m02_a_voided_record_stays_voided_and_its_entry_never_moves(
    client: httpx.AsyncClient, assignment: str
) -> None:
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "ONCE-1")
    event_id = await dose(client, owner, goat, "PPR", farm_today())
    await voided_ok(client, owner, event_id, ask_again=False)
    async with get_sessionmaker()() as db:
        with pytest.raises(DBAPIError) as raised:
            await db.execute(
                text(f"UPDATE health_events SET {assignment} WHERE id = :id"), {"id": event_id}
            )
        assert "A voided health record stays voided" in str(raised.value)
        await db.rollback()


async def test_m02_coverage_never_cites_a_voided_record_and_primed_deletes_are_narrow(
    client: httpx.AsyncClient,
) -> None:
    """The coverage contract refuses a voided record; only an open round's
    credit of an animal with an earlier-dated voided dose record may be
    deleted (the void's primed recheck); a closed round's never; a live
    unlinked twin may be cited."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    given = ago(40)
    primed = await adult(client, owner, "DB-PRIMED")
    older = await dose(client, owner, primed, "FMD", given)
    newer = await dose(client, owner, primed, "FMD", given)
    later_voided = await adult(client, owner, "DB-LATER")
    kept = await seed_dose(farm_id, later_voided, "FMD", given)
    wrong_later = await seed_dose(farm_id, later_voided, "FMD", given + timedelta(days=5))
    twin_goat = await adult(client, owner, "DB-TWIN")
    unlinked = await vaccine(client, owner, twin_goat, given, target="FMD + HS")
    await voided_ok(client, owner, older, ask_again=False)
    await voided_ok(client, owner, wrong_later, ask_again=False)
    task_id = await declared_round(
        farm_id,
        title=FMD_ROUND_TITLE,
        title_key="fmd_vaccination_round",
        on=farm_today(),
        title_args=FMD_TITLE_ARGS | {"due_date": farm_today().isoformat()},
    )
    assert await coverage(task_id) == {}
    insert = text(
        "INSERT INTO health_round_coverage (task_id, animal_id, component, farm_id, "
        "health_event_id, recorded_at) VALUES (:t, :a, 'FMD', :f, :e, timezone('UTC', now()))"
    )
    delete = text("DELETE FROM health_round_coverage WHERE task_id = :t AND animal_id = :a")
    async with get_sessionmaker()() as db:
        with pytest.raises(DBAPIError):
            await db.execute(insert, {"t": task_id, "a": primed, "f": farm_id, "e": older})
        await db.rollback()
    async with get_sessionmaker()() as db:
        for goat, event_id in ((primed, newer), (later_voided, kept), (twin_goat, unlinked)):
            await db.execute(insert, {"t": task_id, "a": goat, "f": farm_id, "e": event_id})
        await db.commit()
    async with get_sessionmaker()() as db:
        await db.execute(delete, {"t": task_id, "a": primed})
        await db.commit()
    async with get_sessionmaker()() as db:
        with pytest.raises(DBAPIError) as refused:
            await db.execute(delete, {"t": task_id, "a": later_voided})
        assert "append-only" in str(refused.value)
        await db.rollback()
    async with get_sessionmaker()() as db:
        await db.execute(insert, {"t": task_id, "a": primed, "f": farm_id, "e": newer})
        await db.execute(
            text(
                "UPDATE tasks SET status = 'DONE', completed_at = timezone('UTC', now()) "
                "WHERE id = :t"
            ),
            {"t": task_id},
        )
        await db.commit()
    async with get_sessionmaker()() as db:
        with pytest.raises(DBAPIError) as refused:
            await db.execute(delete, {"t": task_id, "a": primed})
        assert "append-only" in str(refused.value)
        await db.rollback()


def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("health_event_void", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _migration(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _columns(connection: Connection) -> set[str]:
    rows = connection.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'health_events'"
        )
    )
    return {str(row[0]) for row in rows}


def _event_ids(connection: Connection) -> set[int]:
    return {int(row[0]) for row in connection.execute(text("SELECT id FROM health_events"))}


def _entry_ids(connection: Connection) -> dict[int, int | None]:
    rows = connection.execute(text("SELECT id, entry_id FROM health_events ORDER BY id"))
    return {int(row[0]): (None if row[1] is None else int(row[1])) for row in rows}


def test_m01_the_migration_chains_onto_the_previous_head() -> None:
    migration = _load_migration()
    assert migration.revision == REVISION
    assert migration.down_revision == PARENT
    floor = (BACKEND_DIR / "scripts" / "restore_floor.sh").read_text()
    assert f'"{PARENT}"\n    "{REVISION}"' in floor


async def test_m01_the_migration_backfills_entries_it_can_prove_and_round_trips(
    client: httpx.AsyncClient,
) -> None:
    """Spec 9. Upgrade groups a costed submission by its ledger row only when
    the following identical records add up to the booked amount; otherwise
    only the first record names the entry; a record without a cost is its own
    entry. Downgrade removes the voided records except one an immutable
    restriction action cites, and skips a pending catch-up round."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    for index in range(3):
        await adult(client, owner, f"MIG-{index}")
    vitamin = {"type": "EXAM", "product_name": "B-complex", "cost": 300}
    grouped = [
        json_int(row["id"]) for row in await record_pen(client, owner, "FOUNDATION", **vitamin)
    ]
    twice = [
        json_int(row["id"])
        for row in await record_pen(
            client, owner, "FOUNDATION", **vitamin, same_day_repeat_acknowledged=True
        )
    ]
    mismatched = [
        json_int(row["id"])
        for row in await record_pen(
            client, owner, "FOUNDATION", type="EXAM", product_name="Tonic", cost=90
        )
    ]
    lone = await adult(client, owner, "MIG-LONE", bucket="RESTING")
    no_cost = await dose(client, owner, lone, "PPR", farm_today())
    voided_dose = await seed_dose(farm_id, lone, "Goat Pox", ago(400))
    assert (await voided_ok(client, owner, voided_dose))["catch_up_task_id"] is not None
    (suspected,) = await record(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": lone,
            "type": "EXAM",
            "disease_target": "PPR",
            "suspected_scheduled_disease": True,
        },
    )
    await voided_ok(client, owner, json_int(suspected["id"]))
    catch_up_ids = [task.id for task in await catch_up_rounds(farm_id)]

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(_migration, "downgrade")
            columns = await connection.run_sync(_columns)
            assert not {"voided_at", "voided_by_id", "void_reason", "entry_id"} & columns
            remaining = await connection.run_sync(_event_ids)
            assert voided_dose not in remaining
            assert json_int(suspected["id"]) in remaining
            for task_id in catch_up_ids:
                row = (
                    await connection.execute(
                        text("SELECT status, skip_reason FROM tasks WHERE id = :t"), {"t": task_id}
                    )
                ).one()
                assert row[0] == "SKIPPED"
                assert row[1] == "Older release has no health-record void"
            await connection.execute(
                text(
                    "UPDATE transactions SET amount = amount + 1 "
                    "WHERE source_type = 'HEALTH_EVENT' AND source_id = :s"
                ),
                {"s": mismatched[0]},
            )
            await connection.run_sync(_migration, "upgrade")
            entries = await connection.run_sync(_entry_ids)
            assert all(entries[event] == grouped[0] for event in grouped)
            assert all(entries[event] == twice[0] for event in twice)
            assert entries[mismatched[0]] == mismatched[0]
            assert all(entries[event] is None for event in mismatched[1:])
            assert entries[no_cost] == no_cost
        finally:
            await transaction.rollback()


# ---------------------------------------------------------------------------
# The contract (C01)
# ---------------------------------------------------------------------------
def test_c01_the_void_publishes_a_required_key_and_the_preview_does_not() -> None:
    from app.main import create_app

    schema = create_app().openapi()
    operation = schema["paths"]["/api/health/events/{event_id}/void"]["post"]
    header = next(p for p in operation["parameters"] if p["name"] == "Idempotency-Key")
    assert header["required"] is True
    preview_op = schema["paths"]["/api/health/events/{event_id}/void-preview"]["post"]
    assert all(p["name"] != "Idempotency-Key" for p in preview_op.get("parameters", []))
    assert "combined_targets" in schema["components"]["schemas"]["HealthRoundOut"]["properties"]
    event_out = schema["components"]["schemas"]["HealthEventOut"]["properties"]
    assert {"voided_at", "void_reason", "voided_by_id", "entry_id", "created_by_id"} <= set(
        event_out
    )


def test_c01_the_refusal_sentences_are_pinned_for_the_frontend() -> None:
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    source = SERVER_ERROR_PHRASES_TS.read_text()
    for detail in (ALREADY_VOIDED, OWNER_ONLY, WITHDRAWAL_ACK):
        assert f'"{detail}"' in source, detail


def test_c01_the_generated_client_exports_the_void_hooks() -> None:
    endpoints = (
        Path(__file__).resolve().parent.parent.parent
        / "frontend"
        / "src"
        / "api"
        / "generated"
        / "endpoints.ts"
    )
    if not endpoints.exists():  # backend-only checkout
        pytest.skip("frontend client not present")
    source = endpoints.read_text()
    assert "useVoidEventApiHealthEventsEventIdVoidPost" in source
    assert "usePreviewVoidEventApiHealthEventsEventIdVoidPreviewPost" in source


async def test_r04_a_voided_farm_dose_no_longer_freezes_the_purchase_date(
    client: httpx.AsyncClient,
) -> None:
    """R04 (health-fu-04 and hfu-16 readers): a farm dose recorded on 11 Nov
    stops the purchase being corrected to 12 Nov; voided, it no longer does."""
    from .test_finance_extended import correction_payload
    from .test_hfu_16_dose_entry_guards import dose as dated_dose
    from .test_hfu_16_dose_entry_guards import grower, new_farm

    headers, _farm_id = await new_farm(client, "void-r04@farm.in")
    animal = await grower(client, headers, price=4200.0)
    recorded = await client.post(
        "/api/health/events", json=dated_dose(animal, "PPR", date(2026, 11, 11)), headers=headers
    )
    assert recorded.status_code == 201, recorded.text
    rows = (await client.get("/api/finance", headers=headers)).json()["transactions"]
    (booked,) = [row for row in rows if row["source_type"] == "ANIMAL_PURCHASE"]
    move = correction_payload(
        date="2026-11-12", type="EXPENSE", category="ANIMAL_PURCHASE", amount=4200.0
    )
    blocked = await client.post(
        f"/api/finance/transactions/{booked['id']}/correct", json=move, headers=headers
    )
    assert blocked.status_code == 422, blocked.text
    await voided_ok(
        client, headers, json_int(json_objects(recorded.json())[0]["id"]), ask_again=False
    )
    corrected = await client.post(
        f"/api/finance/transactions/{booked['id']}/correct", json=move, headers=headers
    )
    assert corrected.status_code == 201, corrected.text
