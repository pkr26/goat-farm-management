"""Shared fixtures for the herd-round-deferrals-and-spacing tests.

The one deferral rule (services/vaccine_deferrals) reads dated facts, so
these helpers write them directly with their own dates: services and their
outcomes, kiddings, weighings, pen moves, disease-hold actions and doses.
The sweep's, the routes' and the services' business dates are pinned
together (``pin_day``). A route records a dose only on a past or present
date, so the API tests run in 2026; the sweep-only tests may run in 2027.

Repair 1 (RI14): every helper the cluster's test files share lives here (the
implementer's and the independent tester's, merged: one implementation of
each, with the tester's names kept as aliases), so no cluster test file
imports from another. RI9: no helper answers a deferral refusal by default;
``post_vaccine_answering`` names a goat as given anyway only for the reasons
its caller documents, and fails the test on any other refusal.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import (
    Animal,
    BreedingRecord,
    BucketMove,
    Farm,
    HealthRound,
    HealthRoundExclusion,
    HealthRoundTarget,
    KiddingRecord,
    MovementRestrictionAction,
    Task,
    VaccineDeferral,
    VaccineFitnessMark,
    WeightRecord,
)
from app.services.health import OWED_DOSE_SESSION_ROUND_KEY
from app.simulation import market as _market
from app.utils import today

from .conftest import owner_with_farm
from .test_cadence import age_animal_introduction as age_animal_introduction
from .test_cadence import age_farm_creation as age_farm_creation
from .test_cadence import farm_tasks, herd_rounds, make_animal, purchase_batch, run_ensure
from .type_helpers import Headers, json_int

ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
PRE_KIDDING = "ET + TT pre-kidding"


def pin_day(monkeypatch: pytest.MonkeyPatch, day: date) -> date:
    """The business date of the sweep, the health and task routes and the
    round and task services (each module imported its own ``today``)."""

    def frozen(*_args: object, **_kwargs: object) -> date:
        return day

    for module in (
        "app.services.cadence",
        "app.services.health_rounds",
        "app.api.health",
        "app.api.tasks",
        "app.services.tasks",
    ):
        monkeypatch.setattr(f"{module}.today", frozen)
    return day


pin = pin_day


def pin_routes(monkeypatch: pytest.MonkeyPatch, day: date) -> date:
    """pin_day, and the schemas' 'not in the future' clock too, so a route
    accepts a record dated ``day`` on a pinned 2027 day."""
    pin_day(monkeypatch, day)

    def frozen(*_args: object, **_kwargs: object) -> date:
        return day

    monkeypatch.setattr("app.schemas.common.today", frozen)
    monkeypatch.setattr("app.services.chronology.today", frozen)
    return day


async def sweep(monkeypatch: pytest.MonkeyPatch, farm_id: int, day: date) -> None:
    pin_day(monkeypatch, day)
    await run_ensure(farm_id)


sweep_on = sweep


def place_bakrid_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the deferral rule's loader read the Bakrid calendar (conftest keeps
    it off unless a test replaces the calendar object): replace it with an
    equal copy."""
    monkeypatch.setattr(_market, "BAKRID_DATES_BY_YEAR", dict(_market.BAKRID_DATES_BY_YEAR))


bakrid_calendar_on = place_bakrid_calendar


def no_other_herd_rounds(monkeypatch: pytest.MonkeyPatch, *, keep: Collection[str] = ()) -> None:
    """Switch off the sweep's calendar, young-stock and first PPR and Goat Pox
    rounds (those not in ``keep``): a test owing doses from rounds it
    declares itself (the owed round leaves a goat another open round asks to
    that round, I4). herd-vaccines-01-cadence: the anniversary PPR round
    (_ensure_ppr_round) is gone; a farm's first rounds (_ensure_first_rounds)
    take its place in the sweep."""

    async def none(*_args: object, **_kwargs: object) -> bool:
        return False

    for name in ("_ensure_calendar_rounds", "_ensure_first_rounds", "_ensure_young_stock_rounds"):
        if name not in keep:
            monkeypatch.setattr(f"app.services.cadence.{name}", none)


async def farm(client: httpx.AsyncClient, *, since: date = date(2024, 1, 1)) -> tuple[Headers, int]:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, since)
    return headers, farm_id


async def animal(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    *,
    sex: str = "F",
    born: date | None = None,
    estimated_dob: str | None = "2022-01-01",
) -> int:
    return json_int(
        (
            await make_animal(
                client,
                headers,
                tag,
                sex=sex,
                date_of_birth=born.isoformat() if born is not None else None,
                estimated_dob=None if born is not None else estimated_dob,
            )
        )["id"]
    )


new_animal = animal


async def introduce(farm_id: int, on: date) -> None:
    """The farm's goats arrived on ``on``: their rows and first placements."""
    await age_animal_introduction(farm_id, on)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(BucketMove)
            .where(BucketMove.farm_id == farm_id, BucketMove.from_bucket.is_(None))
            .values(effective_date=on)
        )
        await db.commit()


async def set_bucket(animal_id: int, bucket: str, *, moved_on: date = date(2026, 1, 2)) -> None:
    """Move her to ``bucket`` on ``moved_on`` (a recorded move, as every pen
    change writes one; the rule reads her pen on a day from her moves)."""
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, animal_id)
        assert row is not None
        previous = row.current_bucket
        await db.execute(update(Animal).where(Animal.id == animal_id).values(current_bucket=bucket))
        await db.execute(
            update(BucketMove)
            .where(
                BucketMove.animal_id == animal_id,
                BucketMove.from_bucket.is_(None),
                BucketMove.effective_date > moved_on,
            )
            .values(effective_date=moved_on - timedelta(days=1))
        )
        db.add(
            BucketMove(
                farm_id=row.farm_id,
                animal_id=animal_id,
                from_bucket=previous,
                to_bucket=bucket,
                effective_date=moved_on,
                reason="Deferral test move",
            )
        )
        await db.commit()


async def set_animal(animal_id: int, **values: object) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == animal_id).values(**values))
        await db.commit()


async def service(
    farm_id: int,
    doe_id: int,
    served: date,
    *,
    outcome: str = "CONFIRMED_PREGNANT",
    expected: date | None = None,
    buck_id: int | None = None,
    loss_date: date | None = None,
    result_date: date | None = None,
) -> int:
    """A recorded service of ``doe_id``: by herd buck ``buck_id`` (any
    outcome), else an off-farm buck on an estimated date (the schema allows
    only CONFIRMED_PREGNANT or ABORTED for those)."""
    confirmed = outcome == "CONFIRMED_PREGNANT"
    scanned = outcome in ("CONFIRMED_PREGNANT", "FAILED")
    herd = buck_id is not None
    async with get_sessionmaker()() as db:
        record = BreedingRecord(
            farm_id=farm_id,
            doe_id=doe_id,
            buck_id=buck_id,
            service_origin="HERD" if herd else "EXTERNAL",
            method="NATURAL",
            service_date_estimated=not herd,
            breeding_date=served,
            ultrasound_done=scanned,
            ultrasound_result_date=(
                (result_date or served + timedelta(days=45)) if scanned else None
            ),
            pregnant=True if confirmed else (False if outcome in ("FAILED", "ABORTED") else None),
            kid_count_detected=1 if confirmed else None,
            expected_kidding_date=(expected or served + timedelta(days=150)) if confirmed else None,
            outcome=outcome,
            loss_date=loss_date,
            loss_cause="UNKNOWN" if outcome == "ABORTED" else None,
            loss_recorded_at=datetime(2026, 1, 1) if outcome == "ABORTED" else None,
        )
        db.add(record)
        await db.commit()
        return record.id


async def abort(record_id: int, on: date) -> None:
    """Her pregnancy ``record_id`` was lost on ``on``."""
    async with get_sessionmaker()() as db:
        await db.execute(
            update(BreedingRecord)
            .where(BreedingRecord.id == record_id)
            .values(
                outcome="ABORTED",
                pregnant=False,
                loss_date=on,
                loss_cause="UNKNOWN",
                loss_recorded_at=datetime(2026, 1, 1),
            )
        )
        await db.commit()


async def kidded(farm_id: int, doe_id: int, on: date, record_id: int) -> None:
    async with get_sessionmaker()() as db:
        db.add(
            KiddingRecord(
                farm_id=farm_id, doe_id=doe_id, date=on, breeding_record_id=record_id, parity=1
            )
        )
        await db.commit()


async def weigh(farm_id: int, animal_id: int, on: date, kilograms: float) -> None:
    async with get_sessionmaker()() as db:
        db.add(WeightRecord(farm_id=farm_id, animal_id=animal_id, date=on, weight_kg=kilograms))
        await db.commit()


def noon_utc(day: date) -> datetime:
    """Noon in Asia/Kolkata on ``day`` as the naive UTC instant stored."""
    return datetime.combine(day, time(6, 30), tzinfo=UTC).replace(tzinfo=None)


_noon = noon_utc


async def place_hold(
    farm_id: int,
    animal_id: int,
    keyed_on: date,
    *,
    disease: str = "PPR",
    version: int = 1,
) -> None:
    """A suspected-disease hold keyed in on ``keyed_on`` (no suspicion record)."""
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.id == animal_id)
            .values(
                movement_restricted=True,
                suspected_scheduled_disease=True,
                suspected_disease=disease,
                restriction_reason="Deferral test hold",
                restriction_version=version,
            )
        )
        db.add(
            MovementRestrictionAction(
                farm_id=farm_id,
                animal_id=animal_id,
                restriction_version=version,
                action="PLACED",
                acted_at=_noon(keyed_on),
                action_reference="Deferral test hold",
                disease_target=disease,
            )
        )
        await db.commit()


async def clear_hold(farm_id: int, animal_id: int, cleared_on: date, *, version: int = 1) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.id == animal_id)
            .values(movement_restricted=False, suspected_scheduled_disease=False)
        )
        db.add(
            MovementRestrictionAction(
                farm_id=farm_id,
                animal_id=animal_id,
                restriction_version=version,
                action="CLEARED",
                acted_at=_noon(cleared_on),
                action_reference="AHD ref 42",
            )
        )
        await db.commit()


async def deferral_rows(task_id: int) -> dict[tuple[int, str], VaccineDeferral]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(select(VaccineDeferral).where(VaccineDeferral.task_id == task_id))
        ).scalars()
        return {(row.animal_id, row.programme): row for row in rows}


rows_of = deferral_rows


async def marks_of(animal_id: int) -> list[VaccineFitnessMark]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(VaccineFitnessMark)
                    .where(VaccineFitnessMark.animal_id == animal_id)
                    .order_by(VaccineFitnessMark.id)
                )
            ).scalars()
        )


async def owed_rounds(farm_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.farm_id == farm_id, Task.title_key == OWED_DOSE_SESSION_ROUND_KEY)
                    .order_by(Task.id)
                )
            ).scalars()
        )


owed_rounds_of = owed_rounds


def owed_listing(rounds: list[Task], session: date) -> dict[tuple[str, ...], list[int]]:
    """{components: listed animals} of the owed rounds of ``session``."""
    found: dict[tuple[str, ...], list[int]] = {}
    for task in rounds:
        args: dict[str, Any] = task.title_args or {}
        if args.get("session") != session.isoformat():
            continue
        components = tuple(str(item) for item in args["components"])
        found.setdefault(components, []).extend(int(item) for item in args["animal_ids"])
    return {key: sorted(value) for key, value in found.items()}


async def owed_on(farm_id: int, session: date) -> dict[tuple[str, ...], list[int]]:
    """{components: listed animals} of the owed-dose rounds keyed ``session``."""
    return owed_listing(await owed_rounds(farm_id), session)


async def listed_for(farm_id: int, session: date, programme: str) -> set[int]:
    """The animals the owed rounds keyed ``session`` list for ``programme``."""
    return {
        animal_id
        for components, ids in (await owed_on(farm_id, session)).items()
        if programme in components
        for animal_id in ids
    }


async def latest_round(farm_id: int, key: str) -> Task:
    rounds = await herd_rounds(farm_id, key)
    assert rounds, key
    return rounds[-1]


async def set_status(animal_id: int, status: str, on: date) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal).where(Animal.id == animal_id).values(status=status, status_date=on)
        )
        await db.commit()


async def exclusion_of(task_id: int, animal_id: int) -> HealthRoundExclusion | None:
    async with get_sessionmaker()() as db:
        return await db.get(HealthRoundExclusion, (task_id, animal_id))


async def task_of(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def et_course(
    farm_id: int, animal_id: int, born: date, *, first: int = 60, second: int = 88
) -> None:
    """A kid's complete ET course, at 2 months and 28 days later.

    herd-round-deferrals-and-spacing re-baseline helper: a kid with no ET is
    asked it by the kids' ET round, and the one deferral rule then holds her
    FMD until 7 days after that ET (register CAL-FMD). A test about her other
    vaccines gives her the course first.

    dated-repeats-and-young-stock-guards re-baseline: the booster carries the
    vet's yearly date, so no farm-protocol ET repeat (a meat male's 3 months
    on, a young female's 4: register KNOWN-GAP) puts her on an ET list, and
    holds her FMD, while the test runs."""
    from .test_young_stock_course import seed_dose

    await seed_dose(farm_id, animal_id, ET, born + timedelta(days=first))
    await seed_dose(
        farm_id,
        animal_id,
        ET,
        born + timedelta(days=second),
        next_due=born + timedelta(days=second + 365),
    )


# ---------------------------------------------------------------------------
# Rounds and rows declared by hand (the owed rule reads only their rows)
# ---------------------------------------------------------------------------
async def declared_round(
    farm_id: int,
    components: list[str],
    due: date,
    animal_ids: list[int],
    *,
    title: str = "Owner's herd round",
    status: str = "PENDING",
    taken_in: datetime | None = None,
) -> int:
    """An owner-declared VACCINE herd round of ``components`` listing these
    goats (its snapshot written directly: the owed rule reads only its rows),
    taken in now or at ``taken_in`` (naive UTC, as every stored time)."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            title_key="deferral_test_round",
            title_args={"due_date": due.isoformat()},
            due_date=due,
            category="VACCINE",
            status=status,
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        db.add(HealthRound(farm_id=farm_id, task_id=task.id, required_components=components))
        await db.flush()
        for animal_id in animal_ids:
            target = HealthRoundTarget(farm_id=farm_id, task_id=task.id, animal_id=animal_id)
            if taken_in is not None:
                target.added_at = taken_in
            db.add(target)
        await db.commit()
        return task.id


async def defer(
    farm_id: int,
    task_id: int,
    animal_id: int,
    programme: str,
    deferred_on: date,
    give_from: date | None,
    *,
    reason: str = "FITNESS",
) -> None:
    """A deferral row written directly (only a test that pins the owed
    rule's reading of rows does this; every scenario writes them by real
    snapshots)."""
    async with get_sessionmaker()() as db:
        db.add(
            VaccineDeferral(
                farm_id=farm_id,
                task_id=task_id,
                round_task_id=task_id,
                animal_id=animal_id,
                programme=programme,
                reason=reason,
                deferred_on=deferred_on,
                give_from=give_from,
            )
        )
        await db.commit()


async def mark(farm_id: int, animal_id: int, on: date, signs: list[str]) -> None:
    """A crew's task-less 'Not fit today' mark (recorded by the owner)."""
    async with get_sessionmaker()() as db:
        farm_row = await db.get(Farm, farm_id)
        assert farm_row is not None
        db.add(
            VaccineFitnessMark(
                farm_id=farm_id,
                animal_id=animal_id,
                marked_on=on,
                signs=signs,
                recorded_by_id=farm_row.owner_id,
            )
        )
        await db.commit()


# ---------------------------------------------------------------------------
# Breeding, kidding and hold facts (the independent tester's helpers)
# ---------------------------------------------------------------------------
async def confirmed_pregnancy(
    farm_id: int, doe_id: int, buck_id: int, served: date, ekd: date
) -> int:
    """A herd service scanned pregnant 40 days after it, kidding due ``ekd``."""
    async with get_sessionmaker()() as db:
        record = BreedingRecord(
            farm_id=farm_id,
            doe_id=doe_id,
            buck_id=buck_id,
            service_origin="HERD",
            method="NATURAL",
            service_date_estimated=False,
            breeding_date=served,
            ultrasound_done=True,
            ultrasound_result_date=served + timedelta(days=40),
            pregnant=True,
            kid_count_detected=1,
            expected_kidding_date=ekd,
            outcome="CONFIRMED_PREGNANT",
        )
        db.add(record)
        await db.commit()
        return record.id


async def pending_service(farm_id: int, doe_id: int, buck_id: int, served: date) -> int:
    async with get_sessionmaker()() as db:
        record = BreedingRecord(
            farm_id=farm_id,
            doe_id=doe_id,
            buck_id=buck_id,
            service_origin="HERD",
            method="NATURAL",
            service_date_estimated=False,
            breeding_date=served,
            ultrasound_done=False,
            outcome="PENDING",
        )
        db.add(record)
        await db.commit()
        return record.id


async def record_kidding(farm_id: int, doe_id: int, on: date, record_id: int) -> None:
    async with get_sessionmaker()() as db:
        db.add(
            KiddingRecord(
                farm_id=farm_id, doe_id=doe_id, date=on, breeding_record_id=record_id, parity=1
            )
        )
        await db.commit()


async def suspicion_record(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, on: date, disease: str
) -> None:
    """The real placer: a health record of a suspected scheduled disease."""
    resp = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": "TREATMENT",
            "date": on.isoformat(),
            "disease_target": disease,
            "suspected_scheduled_disease": True,
            "no_medicine_given": True,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text


async def clear_hold_route(client: httpx.AsyncClient, headers: Headers, animal_id: int) -> None:
    current = await client.get(f"/api/health/restrictions/{animal_id}", headers=headers)
    assert current.status_code == 200, current.text
    cleared = await client.post(
        f"/api/health/restrictions/{animal_id}/clear",
        json={
            "expected_restriction_version": current.json()["restriction_version"],
            "clearance_reference": "AHD vet clearance 7/2026",
        },
        headers=headers,
    )
    assert cleared.status_code == 204, cleared.text


def pen_record(task_id: int, expected: list[int], on: date, **extra: object) -> dict[str, Any]:
    return {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "type": "VACCINE",
        "disease_target": "FMD",
        "schedule_template_name": "FMD",
        "task_id": task_id,
        "expected_animal_ids": expected,
        "date": on.isoformat(),
        **extra,
    }


async def move_to(farm_id: int, animal_id: int, bucket: str, on: date) -> None:
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, animal_id)
        assert row is not None
        previous = row.current_bucket
        row.current_bucket = bucket
        db.add(
            BucketMove(
                farm_id=farm_id,
                animal_id=animal_id,
                from_bucket=previous,
                to_bucket=bucket,
                effective_date=on,
                reason="Independent test move",
            )
        )
        await db.commit()


async def hold_action(
    farm_id: int, animal_id: int, action: str, on: date, *, held: bool, version: int = 1
) -> None:
    async with get_sessionmaker()() as db:
        values: dict[str, Any] = {
            "movement_restricted": held,
            "suspected_scheduled_disease": held,
        }
        if held:
            values |= {
                "suspected_disease": "PPR",
                "restriction_reason": "Suspected PPR (independent test)",
                "restriction_version": version,
            }
        await db.execute(update(Animal).where(Animal.id == animal_id).values(**values))
        db.add(
            MovementRestrictionAction(
                farm_id=farm_id,
                animal_id=animal_id,
                restriction_version=version,
                action=action,
                acted_at=noon_utc(on),
                action_reference="Suspected PPR" if held else "AHD clearance ref 9",
                disease_target="PPR" if held else None,
            )
        )
        await db.commit()


async def exclude(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    animal_ids: list[int],
    reason: str,
    **extra: object,
) -> httpx.Response:
    return await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        json={"animal_ids": animal_ids, "reason": reason, **extra},
        headers=headers,
    )


# ---------------------------------------------------------------------------
# RI9: refusals answered only for documented reasons
# ---------------------------------------------------------------------------
VACCINE_DEFERRED = "VACCINE_DEFERRED"


def deferred_refusal(response: httpx.Response) -> dict[int, str]:
    """{goat: her first reason} of a 409 VACCINE_DEFERRED (params aligned:
    animal_ids as decimal strings, reasons), else {}."""
    if response.status_code != 409:
        return {}
    body = response.json()
    if body.get("reason") != VACCINE_DEFERRED:
        return {}
    params = body.get("params") or {}
    ids = [int(item) for item in params.get("animal_ids", [])]
    reasons = [str(item) for item in params.get("reasons", [])]
    assert len(ids) == len(reasons), body
    return dict(zip(ids, reasons, strict=True))


async def post_vaccine_answering(
    client: httpx.AsyncClient,
    headers: Headers,
    body: Mapping[str, Any],
    *,
    given_anyway: Mapping[int, Collection[str]],
    url: str = "/api/health/events",
) -> httpx.Response:
    """Post a vaccine record without vaccine_deferral_given_ids. On a 409
    VACCINE_DEFERRED every refused goat must be a key of ``given_anyway`` and
    her reason in that goat's documented set (any other refusal fails the
    test); then post again naming exactly the refused goats. Returns the
    final response (any other answer is returned as is)."""
    assert "vaccine_deferral_given_ids" not in body, "name goats only through given_anyway"
    first = await client.post(url, json=dict(body), headers=headers)
    refused = deferred_refusal(first)
    if not refused:
        return first
    for animal_id, found in refused.items():
        assert animal_id in given_anyway, (
            f"undocumented deferral refusal of goat {animal_id}: {found}",
            first.json(),
        )
        assert found in given_anyway[animal_id], (
            f"goat {animal_id} refused for {found}, documented {sorted(given_anyway[animal_id])}",
            first.json(),
        )
    return await client.post(
        url,
        json={**dict(body), "vaccine_deferral_given_ids": sorted(refused)},
        headers=headers,
    )


async def record_reviewed_batch_duty(
    client: httpx.AsyncClient,
    headers: Headers,
    body: Mapping[str, Any],
    *,
    preview_url: str = "/api/health/events/preview",
    url: str = "/api/health/events",
) -> httpx.Response:
    """Record a linked batch duty with the linked review's set (R14): the
    review's target_animal_ids become expected_animal_ids, nobody is named as
    given anyway (the review leaves the deferred goats out)."""
    preview_body: dict[str, Any] = {
        key: body[key] for key in ("scope", "bucket", "purchase_batch_id", "task_id") if key in body
    }
    if "date" in body:
        preview_body["event_date"] = body["date"]
    if body.get("dosed_on") is not None:
        preview_body["dosed_on"] = body["dosed_on"]
    review = await client.post(preview_url, json=preview_body, headers=headers)
    assert review.status_code == 200, review.text
    expected = [int(item) for item in review.json()["target_animal_ids"]]
    return await client.post(
        url, json={**dict(body), "expected_animal_ids": expected}, headers=headers
    )


async def kid_courses(farm_id: int, animal_id: int, born: date) -> None:
    """A kid's complete FMD (4 months and 28 days later) and ET (2 months and
    28 days later) courses: the whole-herd FMD round lists him, and no kids'
    ET round holds his FMD (setup rule of repair 1's matrix).
    dated-repeats-and-young-stock-guards re-baseline: the ET booster carries
    the vet's yearly date (no farm-protocol ET repeat lists him)."""
    from app.utils import add_months

    from .test_young_stock_course import seed_dose

    fmd_first = add_months(born, 4)
    et_first = add_months(born, 2)
    await seed_dose(farm_id, animal_id, "FMD", fmd_first)
    await seed_dose(farm_id, animal_id, "FMD", fmd_first + timedelta(days=28))
    await seed_dose(farm_id, animal_id, ET, et_first)
    await seed_dose(
        farm_id,
        animal_id,
        ET,
        et_first + timedelta(days=28),
        next_due=et_first + timedelta(days=28 + 365),
    )


async def fmd_round(monkeypatch: pytest.MonkeyPatch, farm_id: int, day: date) -> int:
    """A real FMD herd round declared and snapshotted on ``day`` (its rows
    written by the snapshot's rule), the business date pinned to ``day``."""
    from .test_hfu_02_release_rounds import herd_round

    pin_day(monkeypatch, day)
    return await herd_round(
        farm_id,
        title_key="fmd_vaccination_round",
        title="FMD vaccination round (repair test) — listed animals only",
        snapshot_day=day,
        title_args={"year": day.year, "month": day.strftime("%B"), "due_date": day.isoformat()},
    )


async def withdrawal_record(farm_id: int, animal_id: int, dosed: date, until: date) -> int:
    """A live treatment record dosed ``dosed`` whose withdrawal runs to ``until``."""
    from app.models import HealthEvent

    async with get_sessionmaker()() as db:
        event = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            date=dosed,
            type="TREATMENT",
            disease_target="Liver fluke",
            withdrawal_until=until,
        )
        db.add(event)
        await db.commit()
        return event.id


async def _seed_dose(farm_id: int, animal_id: int, template: str, on: date) -> int:
    from .test_young_stock_course import seed_dose

    return await seed_dose(farm_id, animal_id, template, on)


async def march_farm(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """The 1 March 2027 farm (register CAL-FMD's first affected day)."""
    goats, _headers = await march_farm_with_headers(client, monkeypatch)
    return goats


async def march_farm_with_headers(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, int], Headers]:
    """march_farm, with the owner's headers."""
    place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    buck = await animal(client, headers, "BUCK", sex="M")
    goats = {
        "buck": buck,
        "farm": farm_id,
        "served_jan30": await animal(client, headers, "S-JAN30"),
        "served_feb20": await animal(client, headers, "S-FEB20"),
        "ekd_mar10": await animal(client, headers, "EKD-MAR10"),
        "kidded_feb20": await animal(client, headers, "K-FEB20"),
        "grower": await animal(client, headers, "GROWER", born=date(2026, 6, 1)),
        "market": await animal(client, headers, "MARKET", sex="M", born=date(2026, 7, 1)),
        "lot": await animal(client, headers, "LOT", sex="M", born=date(2026, 1, 1)),
        "adult_a": await animal(client, headers, "ADULT-A"),
        "adult_b": await animal(client, headers, "ADULT-B"),
    }
    await set_bucket(goats["grower"], "FEMALE_KIDS")
    # Out-of-calendar services (OD-2 records them; it never refuses them).
    await service(
        farm_id, goats["served_jan30"], date(2027, 1, 30), outcome="PENDING", buck_id=buck
    )
    await service(
        farm_id, goats["served_feb20"], date(2027, 2, 20), outcome="PENDING", buck_id=buck
    )
    await service(farm_id, goats["ekd_mar10"], date(2026, 10, 10), expected=date(2027, 3, 10))
    record = await service(farm_id, goats["kidded_feb20"], date(2026, 9, 22))
    await kidded(farm_id, goats["kidded_feb20"], date(2027, 2, 20), record)
    # The grower's FMD course is complete; her lone ET dose (5 Feb) is asked
    # by the March ET booster round, issued later in the same sweep.
    await _seed_dose(farm_id, goats["grower"], "FMD", date(2026, 10, 1))
    await _seed_dose(farm_id, goats["grower"], "FMD", date(2026, 10, 29))
    await _seed_dose(farm_id, goats["grower"], ET, date(2027, 2, 5))
    # Market-ready: 8 months on 1 March, 24 kg, MALE_KIDS; his kid FMD course
    # is complete, so the whole-herd round lists him.
    await weigh(farm_id, goats["market"], date(2027, 2, 20), 24.0)
    await _seed_dose(farm_id, goats["market"], "FMD", date(2026, 11, 1))
    await _seed_dose(farm_id, goats["market"], "FMD", date(2026, 11, 29))
    # The 2027 Qurbani lot (12-24 months on 17 May 2027), market-ready too:
    # inside the 5-month festival hold he is the Bakrid guard's.
    await weigh(farm_id, goats["lot"], date(2027, 2, 20), 30.0)
    return goats, headers


# ---------------------------------------------------------------------------
# Purchase-batch duties and one-goat records on the farm's real today (the
# implementer's batch-and-records helpers, shared)
# ---------------------------------------------------------------------------
ARRIVED_DAYS_AGO = 35


def farm_today() -> date:
    return today("Asia/Kolkata")


async def batch_with_duties(
    client: httpx.AsyncClient, headers: dict[str, str], farm_id: int, *, count: int = 3
) -> tuple[int, list[int], dict[str, Task]]:
    """A batch bought ARRIVED_DAYS_AGO with its protocol duties.
    quarantine-v2 round A, repair 1 re-baseline (S2): its day-4 drench is in
    the log (its step left as it was), so the batch's vaccines reviewed today
    are not held by QUARANTINE_DRENCH_SPACING."""
    from .quarantine_v2_legacy import seed_quarantine_drench

    arrived = farm_today() - timedelta(days=ARRIVED_DAYS_AGO)
    batch_id = await purchase_batch(client, headers, arrived, count=count)
    await seed_quarantine_drench(batch_id)
    async with get_sessionmaker()() as db:
        animals = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )
    duties = {
        task.title_key: task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key is not None
    }
    return batch_id, animals, duties


async def linked_review(
    client: httpx.AsyncClient, headers: dict[str, str], batch_id: int, duty: Task
) -> dict[str, Any]:
    reviewed = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": duty.id},
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    body: dict[str, Any] = reviewed.json()
    return body


async def record_duty(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    batch_id: int,
    duty: Task,
    expected: list[int],
    **extra: object,
) -> httpx.Response:
    return await client.post(
        "/api/health/events",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": expected,
            "type": "VACCINE",
            "product_name": "Protocol dose",
            "task_id": duty.id,
            "date": farm_today().isoformat(),
            **extra,
        },
        headers=headers,
    )


async def quiet_doe(client: httpx.AsyncClient, headers: dict[str, str], farm_id: int) -> int:
    doe = await animal(client, headers, "QUIET-DOE")
    ekd = farm_today() + timedelta(days=5)
    await service(farm_id, doe, ekd - timedelta(days=150), expected=ekd)
    return doe


async def one_animal(
    client: httpx.AsyncClient, headers: dict[str, str], animal_id: int, **extra: object
) -> httpx.Response:
    return await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": "VACCINE",
            "disease_target": "FMD",
            "schedule_template_name": "FMD",
            "date": farm_today().isoformat(),
            **extra,
        },
        headers=headers,
    )


async def farm_other(client: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    from .conftest import owner_with_farm

    headers = await owner_with_farm(client, email="other@farm.in", farm_name="Other Farm")
    return headers, int(headers["X-Farm-Id"])
