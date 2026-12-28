"""hfu-04: the round panel and the pen review warn before a second dose.

health-03 deliberately lists an animal on two open rounds for one vaccine in
three cases: the last month of its catch-up (a kid the kids' round asks and
the herd round must not leave to it), a round left open past its month, and a
round declared before the deploy. The evidence reconciles them, but only once
a dose is recorded (credit_open_rounds). The September scenario: KID-MAY is on
the September PPR herd round and the September 4-month kids' round. The vet
doses from the herd list in the morning; the record is entered at night. In
the afternoon the kids' round's PPR pen review still lists KID-MAY, and it
gets a second live PPR dose. With FMD, two doses days apart also count as the
booster on the schedule page.

Now each target row (GET /rounds/{id}) and each pen-review row (POST
/events/preview) names the other open rounds still asking that animal for the
component (``also_asked_by``), and the marker goes away once either round
records the dose.

The same panel's add control asked for a "new arrival" and listed every
active animal, so a day-2 batch arrival could be added to the Goat Pox round
for a live dose its own day-30 duty gives again. Adding a purchase-batch
animal still in quarantine now needs ``quarantine_acknowledged`` (the vet
ordered the dose during quarantine). The ET + HS panel gets the true gap
(``young_stock_gap_components``: the kids' rounds give ET, not HS), and a
herd round due in the future cannot be started early.

Business dates are frozen in 2025 so doses can be recorded through the API
without postdating the farm's real date.

herd-vaccines-01-cadence re-baseline: the PPR herd round is the 15 December
one (a farm's first PPR round, before it, leaves a kid another open round
asks to that round), so the overlap scenario is the 15 December 2025 one:
the kid in the last month of its catch-up is on the PPR and Goat Pox herd
rounds and December's 4-month kids' round (the Goat Pox round stands in for
the September FMD round of the old scenario). The ET + HS panel is an ET +
HS round's the farm declares: the cadence's 1 May round asks ET only.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import event as sa_event
from sqlalchemy import func, select

from app.api.health import QUARANTINE_ROUND_ADDITION_DETAIL
from app.db import get_engine, get_sessionmaker
from app.models import Animal, HealthRound, HealthRoundTarget, Task
from app.schemas.health import HealthRoundTargetChangeIn
from app.services.health_rounds import ROUND_HAS_NO_MEMBERS_DETAIL
from app.utils import today

from .conftest import owner_with_farm
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_cadence import freeze_business_date, make_animal, round_target_ids, run_ensure
from .test_health_03_independent import new_farm
from .test_health_03_withdrawn_course_asks import course_round, herd_round
from .test_health_extended import make_animal as make_herd_animal
from .test_health_extended import make_batch
from .test_health_safety import _seed_herd_round_task
from .test_hfu_02_independent import declare_round
from .test_young_stock_course import FIRST_DOSE, make_kid, record_round_component
from .type_helpers import Headers, json_int

SEPTEMBER_1 = date(2025, 9, 1)
# herd-vaccines-01-cadence: the day of the 15 December rounds.
DECEMBER_15 = date(2025, 12, 15)


def freeze_panel_date(monkeypatch: pytest.MonkeyPatch, frozen: date) -> None:
    """The panel and the pen review read the farm's business date too."""
    freeze_business_date(monkeypatch, frozen)
    monkeypatch.setattr("app.api.health.today", lambda _timezone=None: frozen)


async def round_rows(
    client: httpx.AsyncClient, headers: Headers, task_id: int
) -> dict[int, dict[str, Any]]:
    read = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert read.status_code == 200, read.text
    return {row["animal_id"]: row for row in read.json()["targets"]}


def asked(row: dict[str, Any]) -> list[tuple[int, str]]:
    return sorted((item["task_id"], item["component"]) for item in row["also_asked_by"])


async def pen_review(
    client: httpx.AsyncClient, headers: Headers, task_id: int, component: str, bucket: str
) -> httpx.Response:
    return await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": bucket,
            "task_id": task_id,
            "round_component": component,
            "allow_partial": True,
        },
        headers=headers,
    )


async def december_overlap(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> tuple[Headers, int, int, int, Task, Task, Task]:
    """The health-03 round-3 farm on 15 Dec 2025 (herd-vaccines-01-cadence
    re-baseline; it was 1 Sep 2025 with the anniversary PPR and the September
    FMD herd rounds): KID-APR (4 months on 15 Apr, in the last month of its
    catch-up) is on the PPR and Goat Pox herd rounds and on December's
    4-month kids' round; KID-NOV (4 months on 20 Nov) only on the kids'
    round."""
    headers, farm_id = await new_farm(client)
    adult = json_int((await make_animal(client, headers, "ADULT"))["id"])
    older = json_int(
        (await make_kid(client, headers, "KID-APR", sex="M", born=date(2024, 12, 15)))["id"]
    )
    younger = json_int(
        (await make_kid(client, headers, "KID-NOV", sex="M", born=date(2025, 7, 20)))["id"]
    )
    freeze_panel_date(monkeypatch, DECEMBER_15)
    await run_ensure(farm_id)
    kids = await course_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"], "December")
    ppr = await herd_round(farm_id, "ppr_vaccination_round", "December")
    pox = await herd_round(farm_id, "goat_pox_round", "December")
    assert await round_target_ids(kids.id) == sorted([older, younger])
    assert await round_target_ids(ppr.id) == sorted([adult, older])
    assert await round_target_ids(pox.id) == sorted([adult, older])
    return headers, adult, older, younger, kids, ppr, pox


async def test_two_open_rounds_listing_one_kid_name_each_other_on_the_panel_and_the_pen_review(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, adult, older, younger, kids, ppr, pox = await december_overlap(client, monkeypatch)

    herd_rows = await round_rows(client, headers, ppr.id)
    assert asked(herd_rows[older]) == [(kids.id, "PPR")]
    marker = herd_rows[older]["also_asked_by"][0]
    # hfu-17 re-baseline: a marker also says what kind of duty asks (another
    # open round here; "batch" is a quarantine animal's protocol duty), with
    # the batch duty's due date and ET + Tetanus flag left at their defaults.
    assert marker == {
        "task_id": kids.id,
        "title_key": FIRST_DOSE,
        "title_args": kids.title_args,
        "title": kids.title,
        "component": "PPR",
        "kind": "round",
        "due_date": None,
        "combined": False,
    }
    assert herd_rows[adult]["also_asked_by"] == []

    kids_rows = await round_rows(client, headers, kids.id)
    assert asked(kids_rows[older]) == sorted([(ppr.id, "PPR"), (pox.id, "Goat Pox")])
    assert kids_rows[younger]["also_asked_by"] == []

    review = await pen_review(client, headers, ppr.id, "PPR", "MALE_KIDS")
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == [older]
    assert [[item["task_id"] for item in row] for row in body["target_animal_also_asked_by"]] == [
        [kids.id]
    ]

    kids_review = await pen_review(client, headers, kids.id, "PPR", "MALE_KIDS")
    assert kids_review.status_code == 200, kids_review.text
    kids_body = kids_review.json()
    assert kids_body["target_animal_ids"] == sorted([older, younger])
    by_animal = dict(
        zip(kids_body["target_animal_ids"], kids_body["target_animal_also_asked_by"], strict=True)
    )
    assert [(item["task_id"], item["component"]) for item in by_animal[older]] == [(ppr.id, "PPR")]
    assert by_animal[younger] == []

    # The whole-scope review (no allow_partial) carries the marker as well.
    whole = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "task_id": kids.id,
            "round_component": "Goat Pox",
        },
        headers=headers,
    )
    assert whole.status_code == 200, whole.text
    whole_by_animal = dict(
        zip(
            whole.json()["target_animal_ids"],
            whole.json()["target_animal_also_asked_by"],
            strict=True,
        )
    )
    assert [item["task_id"] for item in whole_by_animal[older]] == [pox.id]


async def test_the_marker_and_the_pen_review_row_go_once_either_round_records_the_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, adult, older, younger, kids, ppr, pox = await december_overlap(client, monkeypatch)

    recorded = await record_round_component(
        client, headers, ppr.id, bucket="MALE_KIDS", component="PPR", on=DECEMBER_15
    )
    assert recorded.status_code == 201, recorded.text

    kids_rows = await round_rows(client, headers, kids.id)
    # PPR is done in both rounds; Goat Pox is still asked by both.
    assert asked(kids_rows[older]) == [(pox.id, "Goat Pox")]
    herd_rows = await round_rows(client, headers, ppr.id)
    assert herd_rows[older]["also_asked_by"] == []

    review = await pen_review(client, headers, kids.id, "PPR", "MALE_KIDS")
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == [younger]
    assert review.json()["target_animal_also_asked_by"] == [[]]
    assert adult not in review.json()["target_animal_ids"]


async def test_a_skipped_or_excluded_overlap_is_no_longer_marked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a round that still asks is named: excluding KID-APR from the Goat
    Pox herd round, or skipping the kids' round, takes the marker away, and a
    skipped round marks nothing of its own."""
    headers, _adult, older, _younger, kids, ppr, pox = await december_overlap(client, monkeypatch)
    excluded = await client.post(
        f"/api/health/rounds/{pox.id}/exclusions",
        json={"animal_ids": [older], "reason": "Scouring, vaccinate when recovered"},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text
    assert asked((await round_rows(client, headers, kids.id))[older]) == [(ppr.id, "PPR")]
    # The excluded row names nobody either.
    assert (await round_rows(client, headers, pox.id))[older]["also_asked_by"] == []

    skipped = await client.post(
        f"/api/tasks/{kids.id}/skip",
        json={"reason": "Overdue; the herd rounds cover it"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    assert (await round_rows(client, headers, ppr.id))[older]["also_asked_by"] == []
    assert all(
        row["also_asked_by"] == [] for row in (await round_rows(client, headers, kids.id)).values()
    )


async def count_statements(client: httpx.AsyncClient, method: str, url: str, **kwargs: Any) -> int:
    statements: list[str] = []

    def capture(
        _conn: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: object,
    ) -> None:
        statements.append(statement)

    engine = get_engine().sync_engine
    sa_event.listen(engine, "before_cursor_execute", capture)
    try:
        response = await client.request(method, url, **kwargs)
    finally:
        sa_event.remove(engine, "before_cursor_execute", capture)
    assert response.status_code == 200, response.text
    return len(statements)


async def herd_with_rounds(
    client: httpx.AsyncClient, email: str, animals: int, rounds: int
) -> tuple[Headers, list[int]]:
    headers = await owner_with_farm(client, email=email, farm_name=f"Farm of {email}")
    for index in range(animals):
        await make_herd_animal(client, headers, tag=f"DOE-{index:03d}")
    task_ids = [
        await _seed_herd_round_task(headers, "PPR vaccination round — all animals")
        for _ in range(rounds)
    ]
    return headers, task_ids


async def test_a_round_with_no_overlap_reads_empty_markers_and_the_read_stays_bounded(
    client: httpx.AsyncClient,
) -> None:
    """One set-based query per page: the panel read and the pen review cost
    the same number of statements for 2 animals on 1 round as for 40 animals
    each on 4 rounds (every target asked again by 3 others)."""
    small, (alone,) = await herd_with_rounds(client, "small@farm.in", animals=2, rounds=1)
    rows = await round_rows(client, small, alone)
    assert len(rows) == 2
    assert all(row["also_asked_by"] == [] for row in rows.values())
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": alone,
            "round_component": "PPR",
        },
        headers=small,
    )
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_also_asked_by"] == [[], []]

    large, large_rounds = await herd_with_rounds(client, "large@farm.in", animals=40, rounds=4)
    large_rows = await round_rows(client, large, large_rounds[0])
    assert len(large_rows) == 40
    assert all(
        [item["task_id"] for item in row["also_asked_by"]] == large_rounds[1:]
        for row in large_rows.values()
    )

    small_read = await count_statements(client, "GET", f"/api/health/rounds/{alone}", headers=small)
    large_read = await count_statements(
        client, "GET", f"/api/health/rounds/{large_rounds[0]}", headers=large
    )
    assert large_read == small_read

    def preview(task_id: int) -> dict[str, Any]:
        return {
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "round_component": "PPR",
        }

    small_review = await count_statements(
        client, "POST", "/api/health/events/preview", json=preview(alone), headers=small
    )
    large_review = await count_statements(
        client, "POST", "/api/health/events/preview", json=preview(large_rounds[0]), headers=large
    )
    assert large_review == small_review


async def target_count(task_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(HealthRoundTarget)
                    .where(HealthRoundTarget.task_id == task_id)
                )
            ).scalar_one()
        )


async def batch_animal_ids(batch_id: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )


async def test_adding_a_batch_animal_in_quarantine_needs_the_vets_order(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    await make_herd_animal(client, headers, tag="HERD-1")
    task_id = await _seed_herd_round_task(headers, "Goat Pox round (2025)")
    # quarantine-v2 round A, repair 1 re-baseline (S3): bought 11 days ago,
    # its day-4 drench a week old, so the vet's addition is not refused as
    # near her drench.
    batch = await make_batch(
        client,
        headers,
        count=1,
        create_animals=True,
        date=(today() - timedelta(days=11)).isoformat(),
    )
    await seed_quarantine_drench(batch["id"])
    (arrival,) = await batch_animal_ids(batch["id"])
    latecomer = json_int((await make_herd_animal(client, headers, tag="LATE-1"))["id"])
    before = await target_count(task_id)

    refused = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        json={"animal_ids": [latecomer, arrival], "reason": "Day-2 arrival"},
        headers=headers,
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == QUARANTINE_ROUND_ADDITION_DETAIL
    # Nothing is inserted, not even the eligible animal of the same request.
    assert await target_count(task_id) == before

    added = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        json={
            "animal_ids": [arrival],
            "reason": "Vet ordered Goat Pox now: outbreak in the village",
            "quarantine_acknowledged": True,
        },
        headers=headers,
    )
    assert added.status_code == 200, added.text
    assert arrival in {row["animal_id"] for row in added.json()["targets"]}

    # An animal entered straight into QUARANTINE without a batch owns no
    # protocol: it joins like any other animal.
    orphan = json_int(
        (await make_herd_animal(client, headers, tag="MIDQ-IMPORT", bucket="QUARANTINE"))["id"]
    )
    plain = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        json={"animal_ids": [orphan], "reason": "Imported mid-quarantine, no batch"},
        headers=headers,
    )
    assert plain.status_code == 200, plain.text
    assert orphan in {row["animal_id"] for row in plain.json()["targets"]}

    # A replay of the acknowledged addition is not refused again.
    replay = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        json={
            "animal_ids": [arrival],
            "reason": "Vet ordered Goat Pox now: outbreak in the village",
            "quarantine_acknowledged": True,
        },
        headers=headers,
    )
    assert replay.status_code == 200, replay.text

    # The add control's picker tells the two quarantine cases apart.
    options = await client.get("/api/health/animals?limit=100", headers=headers)
    assert options.status_code == 200, options.text
    flags = {row["id"]: row["in_batch_quarantine"] for row in options.json()["animals"]}
    assert flags[arrival] is True
    assert flags[orphan] is False
    assert flags[latecomer] is False

    # The flag is a strict boolean, and only the addition reads it.
    with pytest.raises(ValidationError):
        HealthRoundTargetChangeIn.model_validate(
            {"animal_ids": [1], "reason": "x", "quarantine_acknowledged": "yes"}
        )
    assert HealthRoundTargetChangeIn(animal_ids=[1], reason="x").quarantine_acknowledged is False


async def test_a_herd_round_due_in_the_future_cannot_be_started(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    await make_herd_animal(client, headers, tag="HERD-1")
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=int(headers["X-Farm-Id"]),
            title="PPR vaccination round — all animals",
            due_date=today() + timedelta(days=10),
            status="PENDING",
            category="VACCINE",
            auto_generated=True,
        )
        db.add(task)
        await db.commit()
        task_id = task.id
    started = await client.post(f"/api/health/rounds/{task_id}/start", headers=headers)
    assert started.status_code == 409, started.text
    assert started.json()["detail"] == "This linked health duty is not due yet"
    async with get_sessionmaker()() as db:
        assert await db.get(HealthRound, task_id) is None


async def test_the_et_hs_round_reports_hs_as_the_young_stock_gap(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ET + HS round leaves out kids under 4 months (HS's first-dose
    age since health-07; ET's is 2): the kids' rounds give them ET, but
    nothing gives them HS before next May. The FMD round's kids get FMD from
    the kids' rounds: no gap.

    herd-vaccines-01-cadence re-baseline: the cadence's 1 May round asks ET
    only, gated at ET's 2 months: the 1.7-month kid is left out with no gap
    (the kids' rounds give ET). An ET + HS round the farm declares that day
    reports HS as the gap, gated at 4 months, as before."""
    headers, farm_id = await new_farm(client)
    await make_animal(client, headers, "ADULT")
    await make_kid(client, headers, "KID-MAR", sex="F", born=date(2025, 3, 10))

    freeze_panel_date(monkeypatch, date(2025, 5, 1))
    await run_ensure(farm_id)
    may = await herd_round(farm_id, "et_hs_premonsoon_round")
    may_read = await client.get(f"/api/health/rounds/{may.id}", headers=headers)
    assert may_read.status_code == 200, may_read.text
    may_body = may_read.json()
    assert may_body["young_stock_animals"] == 1
    assert may_body["young_stock_gap_components"] == []
    assert may_body["young_stock_min_age_months"] == 2
    et_hs = await declare_round(
        farm_id,
        title_key=None,
        title="ET + HS pre-monsoon round ({year})",
        snapshot_day=date(2025, 5, 1),
    )
    read = await client.get(f"/api/health/rounds/{et_hs}", headers=headers)
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["young_stock_animals"] == 1
    assert body["young_stock_gap_components"] == ["Haemorrhagic Septicaemia (HS)"]
    assert body["young_stock_min_age_months"] == 4

    freeze_panel_date(monkeypatch, SEPTEMBER_1)
    await run_ensure(farm_id)
    fmd = await herd_round(farm_id, "fmd_vaccination_round", "September")
    fmd_body = (await client.get(f"/api/health/rounds/{fmd.id}", headers=headers)).json()
    assert fmd_body["young_stock_gap_components"] == []
    assert fmd_body["young_stock_min_age_months"] == 4

    kids = await course_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"], "September")
    kids_body = (await client.get(f"/api/health/rounds/{kids.id}", headers=headers)).json()
    assert kids_body["young_stock_gap_components"] == []
    assert kids_body["young_stock_min_age_months"] is None


async def test_a_ccpp_round_is_gated_at_its_own_age_and_names_ccpp_as_the_gap(
    client: httpx.AsyncClient,
) -> None:
    """health-07: every round is gated at its programmes' first-dose age,
    CCPP's placeholder 3 months included; the kids' course gives no CCPP, so
    a kid it leaves out has nothing else to get it from."""
    headers = await owner_with_farm(client)
    await make_herd_animal(client, headers, tag="HERD-1")
    task_id = await _seed_herd_round_task(headers, "CCPP round (2025)")
    body = (await client.get(f"/api/health/rounds/{task_id}", headers=headers)).json()
    assert body["required_components"] == ["CCPP"]
    assert body["young_stock_gap_components"] == ["CCPP"]
    assert body["young_stock_min_age_months"] == 3


SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parent.parent.parent
    / "frontend"
    / "src"
    / "lib"
    / "server-error-phrases.ts"
)


def test_the_refusals_are_pinned_byte_exact_for_the_telugu_crew() -> None:
    """The client localizes both refusals by their exact English detail, and
    shows the confirmation box on the quarantine one."""
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    source = SERVER_ERROR_PHRASES_TS.read_text("utf-8")
    assert json.dumps(QUARANTINE_ROUND_ADDITION_DETAIL) in source
    assert json.dumps(ROUND_HAS_NO_MEMBERS_DETAIL) in source
