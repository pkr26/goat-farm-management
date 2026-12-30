"""One small quarantine shed for the repair-5 tests of quarantine-v2 round B.

``World`` drives everything through the API on pinned farm days, counted from
the purchase day (day 1): ``w.at(18)`` pins day 18, ``w.sweep(18)`` also runs
the cadence sweep of that day. It keeps the batch bought last and its goats.
The readings (``pregnant``, ``OPEN_SCAN``, ``POOL_OK``) and the few steps the
tests repeat (the day-30 visit, a result entered again, the seller's word, a
person's skip) live here too, so each test reads as the farm's own story.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db import get_sessionmaker
from app.models import Animal, BreedingRecord, Task
from app.services.quarantine_settle import settle_quarantine
from app.services.retention import run_retention_sweep

from .conftest import owner_with_farm
from .medicine_register_helpers import register_product
from .quarantine_v2_b_helpers import (
    arrival,
    bars_of,
    buy_on,
    complete,
    count,
    investigations_of,
    lab,
    page,
    results,
    sample_of,
    samples,
    treat,
    void_result,
    void_sample,
)
from .quarantine_v2_helpers import (
    day_of,
    farm,
    listed_on,
    progress,
    record,
    record_reviewed,
    review,
    step,
    sweep,
)
from .test_cadence import age_farm_creation
from .test_quarantine_v2_b_independent import (
    BOUGHT,
    _every_other_step_done,
    _four_group_products,
    _pin_everywhere,
    _status_change,
)
from .type_helpers import Headers, JsonObject

OPEN_SCAN: JsonObject = lab("PREGNANCY_SCAN", "OPEN", scan_route="TRANSRECTAL")
NOT_SURE_SCAN: JsonObject = lab("PREGNANCY_SCAN", "NOT_SURE")
POOL_OK: JsonObject = count(0, sedimentation_done=True, fasciola_epg=0, amphistome_epg=0)
FLUKE_POOL: JsonObject = count(0, sedimentation_done=True, fasciola_epg=20, amphistome_epg=0)
SKIN_KEYS = ("quarantine_skin_treatment", "quarantine_skin_repeat", "quarantine_skin_repeat_late")
MANGE_KEYS = ("quarantine_mange_treatment", "quarantine_mange_repeat")
VISIT_KEY = "quarantine_vet_visit"


def pregnant(day: int, kids: int | None = 2, **extra: object) -> JsonObject:
    """A scan that found her ``day`` days in kid."""
    row = lab("PREGNANCY_SCAN", "PREGNANT", scan_route="TRANSABDOMINAL", gestation_day=day, **extra)
    if kids is not None:
        row["kid_count"] = kids
    return row


_SHELF: tuple[tuple[str, str, float], ...] = (
    ("fenbendazole", "Fenbendazole 2.5%", 25),
    ("levamisole", "Levamisole 3%", 30),
    ("ivermectin", "Ivermectin oral 0.08%", 0.8),
    ("closantel", "Closantel 5%", 50),
    ("triclabendazole", "Triclabendazole 10%", 100),
    ("oxyclozanide", "Oxyclozanide 3.4%", 34),
)


@dataclass(frozen=True)
class Shelf:
    """The registered drench medicines, by drug."""

    ids: Mapping[str, int]

    @property
    def four(self) -> list[int]:
        """The quarantine's four drugs."""
        return self.of("fenbendazole", "levamisole", "ivermectin", "closantel")

    def of(self, *drugs: str) -> list[int]:
        return [self.ids[drug] for drug in drugs]

    def but(self, *drugs: str) -> list[int]:
        """The four less these."""
        return [item for item in self.four if item not in self.of(*drugs)]


class World:
    """The farm, its pinned day, and the batch bought last."""

    def __init__(self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
        self.client = client
        self.monkeypatch = monkeypatch
        self.day = BOUGHT
        self.headers: Headers = {}
        self.farm_id = 0
        self.batch = 0
        self.goats: list[int] = []

    @classmethod
    async def start(
        cls, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, *, email: str = ""
    ) -> World:
        """A new farm (``email``: of another owner, for a second farm)."""
        world = cls(client, monkeypatch)
        if email:
            world.headers = await owner_with_farm(client, email=email)
            world.farm_id = int(world.headers["X-Farm-Id"])
            await age_farm_creation(world.farm_id, date(2024, 1, 1))
        else:
            world.headers, world.farm_id = await farm(client)
        _pin_everywhere(monkeypatch, BOUGHT)
        return world

    # -- the calendar -------------------------------------------------------
    def d(self, number: int) -> date:
        """Farm day ``number`` (day 1: the first purchase)."""
        return day_of(BOUGHT, number)

    def n(self, day: date | None) -> int | None:
        return None if day is None else (day - BOUGHT).days + 1

    def at(self, number: int) -> date:
        """Pin farm day ``number``: a record voided on it is voided that day."""
        self.day = _pin_everywhere(self.monkeypatch, self.d(number))
        noon = datetime.combine(self.day, time(6, 30))
        self.monkeypatch.setattr("app.services.health_void.utcnow", lambda: noon)
        return self.day

    async def sweep(self, number: int | None = None) -> None:
        if number is not None:
            self.at(number)
        await sweep(self.monkeypatch, self.farm_id, self.day)
        _pin_everywhere(self.monkeypatch, self.day)

    async def settle_now(self) -> int:
        """The settle step of a sweep, at this very moment: how much it changed."""
        async with get_sessionmaker()() as db:
            done = await settle_quarantine(db, self.farm_id, day=self.day, sweep=True)
            await db.commit()
            return done.total

    # -- goats and batches --------------------------------------------------
    async def buy(
        self, count: int = 2, sex: str = "M", age: float = 16, **extra: Any
    ) -> tuple[int, list[int]]:
        self.batch, self.goats = await buy_on(
            self.client,
            self.headers,
            self.monkeypatch,
            self.day,
            count=count,
            sex=sex,
            avg_age_months=age,
            **extra,
        )
        _pin_everywhere(self.monkeypatch, self.day)
        return self.batch, self.goats

    async def goat(self, animal_id: int) -> Animal:
        async with get_sessionmaker()() as db:
            found = await db.get(Animal, animal_id)
            assert found is not None
            return found

    async def exit(self, animal_id: int, body: Mapping[str, object]) -> httpx.Response:
        return await _status_change(self.client, self.headers, animal_id, dict(body))

    async def dies(self, animal_id: int, code: str = "UNKNOWN") -> None:
        gone = await self.exit(animal_id, {"new_status": "DEAD", "mortality_cause_code": code})
        assert gone.status_code == 200, gone.text

    async def pregnancies(self, doe_id: int) -> list[BreedingRecord]:
        async with get_sessionmaker()() as db:
            return list(
                (
                    await db.execute(
                        select(BreedingRecord)
                        .where(BreedingRecord.doe_id == doe_id)
                        .order_by(BreedingRecord.id)
                    )
                ).scalars()
            )

    async def bars(self, animal_id: int) -> list[str]:
        """The reasons of her live breeding bars."""
        return [bar.reason for bar in await bars_of(animal_id) if bar.voided_at is None]

    async def cases(self, animal_id: int) -> list[tuple[str, str]]:
        """Her live brucellosis cases: (kind, status)."""
        return [
            (row.kind, row.status)
            for row in await investigations_of(animal_id)
            if row.voided_at is None
        ]

    # -- duties -------------------------------------------------------------
    async def tasks(self, *keys: str, status: str | None = "PENDING") -> list[Task]:
        """The farm's duties of these title keys (every quarantine duty when
        none is named), by due day."""
        async with get_sessionmaker()() as db:
            query = select(Task).where(Task.farm_id == self.farm_id)
            if keys:
                query = query.where(Task.title_key.in_(keys))
            if status is not None:
                query = query.where(Task.status == status)
            return list((await db.execute(query.order_by(Task.due_date, Task.id))).scalars())

    async def one(self, key: str, *, goat: int | None = None) -> Task:
        """The one PENDING duty of that key (naming that goat)."""
        rows = [
            task
            for task in await self.tasks(key)
            if goat is None or goat in listed_on(task) or task.animal_id == goat
        ]
        assert len(rows) == 1, (key, goat, [(task.id, task.title_args) for task in rows])
        return rows[0]

    async def asked(self, *keys: str) -> list[tuple[str, int | None]]:
        """The PENDING duties of these keys: (key, farm day due)."""
        return [(str(task.title_key), self.n(task.due_date)) for task in await self.tasks(*keys)]

    async def asked_of(self, animal_id: int, *keys: str) -> list[tuple[str, int | None]]:
        return [
            (str(task.title_key), self.n(task.due_date))
            for task in await self.tasks(*keys)
            if animal_id in listed_on(task) or task.animal_id == animal_id
        ]

    async def done(self, task_id: int) -> httpx.Response:
        return await complete(self.client, self.headers, task_id)

    async def finish(self, key: str, *, goat: int | None = None) -> None:
        """Tap Done on the one PENDING duty of that key; it is accepted."""
        tapped = await self.done((await self.one(key, goat=goat)).id)
        assert tapped.status_code == 200, tapped.text

    async def skip(self, task_id: int, reason: str = "Not needed") -> httpx.Response:
        return await self.client.post(
            f"/api/tasks/{task_id}/skip", json={"reason": reason}, headers=self.headers
        )

    async def leave_out(
        self, task_id: int, goats: Sequence[int], reason: str, **extra: object
    ) -> httpx.Response:
        return await self.client.post(
            f"/api/quarantine/steps/{task_id}/leave-out",
            json={"animal_ids": list(goats), "reason": reason, **extra},
            headers=self.headers,
        )

    async def release(self) -> httpx.Response:
        """Tap Done on the batch's release duty."""
        rows = [
            task
            for task in await self.tasks("quarantine_release", "quarantine_release_males")
            if task.purchase_batch_id == self.batch
        ]
        assert rows, "the batch has no release duty waiting"
        return await self.done(rows[-1].id)

    async def rest_done(self) -> None:
        """The crew worked every other prerequisite of the batch's release."""
        await _every_other_step_done(self.batch)

    # -- the arrival check, samples and results -----------------------------
    async def arrival(
        self, rows: Sequence[JsonObject], on: date | None = None, **extra: Any
    ) -> JsonObject:
        batch = int(extra.pop("batch", self.batch))
        return await arrival(
            self.client, self.headers, batch, list(rows), on=on or self.day, **extra
        )

    async def void_check(self, check: JsonObject, reason: str = "A typing mistake") -> None:
        answer = await self.client.post(
            f"/api/quarantine/arrival-inspections/{check['inspection']['id']}/void",
            json={"reason": reason},
            headers=self.headers,
        )
        assert answer.status_code == 200, answer.text

    async def clear(self, finding_id: int, reference: str = "Vet note 12") -> None:
        answer = await self.client.post(
            f"/api/quarantine/findings/{finding_id}/clear",
            json={"clearance_kind": "VET_NOTE", "reference": reference, "vet_name": "Dr Rao"},
            headers=self.headers,
        )
        assert answer.status_code == 200, answer.text

    async def batch_page(self, batch: int | None = None) -> JsonObject:
        answer = await self.client.get(
            f"/api/quarantine/batches/{batch or self.batch}", headers=self.headers
        )
        assert answer.status_code == 200, answer.text
        found: JsonObject = answer.json()
        return found

    async def page(self, task_id: int) -> JsonObject:
        return await page(self.client, self.headers, task_id)

    async def samples(
        self, task_id: int, rows: Sequence[JsonObject], on: date | None = None, **extra: Any
    ) -> JsonObject:
        return await samples(
            self.client, self.headers, task_id, list(rows), on=on or self.day, **extra
        )

    async def sampled(
        self, key: str, goat: int, kind: str, *readings: JsonObject, **extra: Any
    ) -> JsonObject:
        """One goat's row on the one PENDING duty of ``key``; its sample."""
        duty = await self.one(key, goat=goat)
        row: JsonObject = {"animal_id": goat, "kind": kind, "results": list(readings)}
        if readings and kind == "SERUM":
            row["tests"] = [str(reading["test"]) for reading in readings]
        row.update(extra)
        return sample_of(await self.samples(duty.id, [row]), goat, kind)

    async def no_sample(self, key: str, goat: int, kind: str, why: str = "Not caught") -> None:
        duty = await self.one(key, goat=goat)
        await self.samples(duty.id, [{"animal_id": goat, "kind": kind, "no_sample_reason": why}])

    async def results(self, sample_id: int, rows: Sequence[JsonObject]) -> JsonObject:
        return await results(self.client, self.headers, sample_id, list(rows))

    async def void_result(self, result_id: int, reason: str = "Wrong pot read") -> None:
        await void_result(self.client, self.headers, result_id, reason)

    async def void_sample(self, sample_id: int, reason: str = "Wrong goat's tube") -> None:
        await void_sample(self.client, self.headers, sample_id, reason)

    async def enter_again(self, sample: JsonObject, reading: JsonObject) -> JsonObject:
        """The live result of that test is voided and entered again."""
        live = next(
            row
            for row in sample["results"]
            if row["test"] == reading["test"] and row["voided_at"] is None
        )
        await self.void_result(int(live["id"]), "Typed wrong")
        return await self.results(int(sample["id"]), [reading])

    async def results_of(self, goat: int, kind: str) -> list[JsonObject]:
        """Her live samples of that kind with their results, oldest first."""
        shown = await self.client.get(
            "/api/health/test-results", params={"animal_id": goat}, headers=self.headers
        )
        assert shown.status_code == 200, shown.text
        rows: list[JsonObject] = [row for row in shown.json()["samples"] if row["kind"] == kind]
        return rows[::-1]

    async def pool(
        self, reading: JsonObject | None = POOL_OK, *, johnes: bool = False
    ) -> JsonObject:
        """The day-1 dung sample: the pool (with its reading) and, with
        ``johnes``, each goat's own negative Johne's PCR."""
        (duty,) = [
            task
            for task in await self.tasks("quarantine_dung_sample")
            if task.purchase_batch_id == self.batch
        ]
        rows: list[JsonObject] = [
            {
                "animal_id": None,
                "kind": "FEC_POOLED",
                "pool_animal_ids": self.goats[:10],
                "results": [reading] if reading is not None else [],
            }
        ]
        if johnes:
            rows += [
                {
                    "animal_id": goat,
                    "kind": "JOHNES_FAECES",
                    "results": [lab("JOHNES_PCR", "NEGATIVE")],
                }
                for goat in self.goats
            ]
        return await self.samples(duty.id, rows)

    async def visit(
        self,
        *,
        rbpt: Mapping[int, str | None] | None = None,
        scans: Mapping[int, JsonObject] | None = None,
        elisa: Mapping[int, str] | None = None,
        apart: bool = True,
        on: date | None = None,
        **extra: Any,
    ) -> JsonObject:
        """The day-30 visit: every goat of the batch bled (RBPT negative
        unless ``rbpt`` says otherwise; None: at the lab) and every female
        scanned (empty unless ``scans`` says otherwise)."""
        (duty,) = [
            task for task in await self.tasks(VISIT_KEY) if task.purchase_batch_id == self.batch
        ]
        rows: list[JsonObject] = []
        for goat in self.goats:
            reading = (rbpt or {}).get(goat, "NEGATIVE")
            answers = [lab("RBPT", reading)] if reading is not None else []
            tests = ["RBPT"]
            if elisa is not None:
                tests.append("JOHNES_ELISA")
                answers.append(lab("JOHNES_ELISA", elisa.get(goat, "NEGATIVE")))
            rows.append({"animal_id": goat, "kind": "SERUM", "tests": tests, "results": answers})
            if (await self.goat(goat)).sex == "F":
                rows.append(
                    {
                        "animal_id": goat,
                        "kind": "PREGNANCY_SCAN",
                        "results": [(scans or {}).get(goat, OPEN_SCAN)],
                    }
                )
        return await self.samples(duty.id, rows, on=on, sexes_apart=apart, **extra)

    async def confirm(self, goat: int, outcome: str, *, key: str = "confirm") -> JsonObject:
        """Her reactor's iELISA through the case's confirmation duty."""
        return await self.sampled(
            f"quarantine_brucellosis_{key}", goat, "SERUM", lab("IELISA", outcome)
        )

    # -- doses --------------------------------------------------------------
    async def four_drugs(self) -> list[int]:
        """Fenbendazole, levamisole, ivermectin and closantel on the shelf."""
        return await _four_group_products(self.client, self.headers)

    async def shelf(self) -> Shelf:
        """The four drugs, triclabendazole and oxyclozanide, registered."""
        made = {
            code: int(
                (
                    await register_product(
                        self.client, self.headers, name, ingredients=[(code, strength)]
                    )
                )["id"]
            )
            for code, name, strength in _SHELF
        }
        return Shelf(made)

    async def counted(
        self,
        readings: Mapping[int, int | None],
        key: str = "quarantine_dung_counts",
        *,
        goat: int | None = None,
        on: date | None = None,
    ) -> JsonObject:
        """These goats' own pots on the count duty (None: at the laboratory)."""
        duty = await self.one(key, goat=goat)
        rows: list[JsonObject] = [
            {
                "animal_id": animal_id,
                "kind": "FEC",
                "results": [count(epg)] if epg is not None else [],
            }
            for animal_id, epg in readings.items()
        ]
        return await self.samples(duty.id, rows, on=on)

    async def cautions(
        self, duty: Task, goats: Sequence[int], products: Sequence[int]
    ) -> list[tuple[str, int]]:
        """What the medicine check marks for this drench: (mark, goat)."""
        answer = await self.client.post(
            "/api/health/events/medicine-check",
            json={
                "scope": "batch",
                "purchase_batch_id": self.batch,
                "type": "DEWORMING",
                "task_id": duty.id,
                "date": self.day.isoformat(),
                "product_ids": list(products),
                "animal_ids": list(goats),
            },
            headers=self.headers,
        )
        assert answer.status_code == 200, answer.text
        return [(str(row["kind"]), int(row["animal_id"])) for row in answer.json()["cautions"]]

    async def own_record(
        self,
        goat: int,
        products: Sequence[int],
        on: date | None = None,
        *,
        kind: str = "DEWORMING",
        **extra: object,
    ) -> httpx.Response:
        """A dose recorded on her own page."""
        return await self.client.post(
            "/api/health/events",
            json={
                "animal_id": goat,
                "type": kind,
                "date": (on or self.day).isoformat(),
                "product_ids": list(products),
                **extra,
            },
            headers=self.headers,
        )

    async def listed(self, duty: Task) -> tuple[list[int], dict[int, str]]:
        """A batch duty's review today: who it lists, and why not the others."""
        shown = await review(
            self.client, self.headers, self.batch, duty, event_date=self.day.isoformat()
        )
        left = {int(row["animal_id"]): str(row["reason"]) for row in shown["not_listed"]}
        return [int(goat) for goat in shown["target_animal_ids"]], left

    async def drench(self, products: Sequence[int], key: str = "quarantine_deworm") -> JsonObject:
        """The drench step recorded today for its reviewed goats."""
        duty = await step(self.batch, key)
        given = await record_reviewed(
            self.client, self.headers, self.batch, duty, on=self.day, product_ids=list(products)
        )
        assert given.status_code == 201, given.text
        return {"events": given.json()}

    async def worked(self, through: int) -> None:
        """The crew recorded every scheduled drench and vaccine of the batch due
        by day ``through``, each on its own day (the batch bought on day 1)."""
        await progress(
            self.client, self.headers, self.batch, BOUGHT, self.monkeypatch, through=through
        )
        self.at((self.day - BOUGHT).days + 1)

    async def vaccinate(self, key: str) -> list[int]:
        """The vaccine step recorded today for the goats its review lists."""
        given = await record_reviewed(
            self.client, self.headers, self.batch, await step(self.batch, key), on=self.day
        )
        assert given.status_code == 201, given.text
        return [int(row["animal_id"]) for row in given.json()]

    async def drench_these(
        self, duty: Task, goats: Sequence[int], products: Sequence[int], **extra: Any
    ) -> httpx.Response:
        return await record(
            self.client,
            self.headers,
            self.batch,
            duty,
            list(goats),
            on=self.day,
            product_ids=list(products),
            **extra,
        )

    async def treat(self, goat: int, drugs: list[str], on: date | None = None, **extra: Any) -> int:
        return await treat(self.farm_id, goat, drugs, on or self.day, **extra)

    async def treated_all(self, number: int) -> None:
        """Every goat of the batch had the four drugs on day ``number``."""
        for goat in self.goats:
            await self.treat(
                goat,
                ["fenbendazole", "levamisole", "ivermectin", "closantel"],
                self.d(number),
                product="Quarantine drench",
                event_type="DEWORMING",
                route="ORAL",
            )

    async def pour_on(self, *goats: int, on: date | None = None) -> list[int]:
        """The shed's skin drug on these goats (every goat of the batch)."""
        return [
            await self.treat(goat, ["deltamethrin"], on) for goat in (goats or tuple(self.goats))
        ]

    async def inject(self, goat: int, on: date | None = None) -> int:
        """The vet's ivermectin injection."""
        return await self.treat(
            goat, ["ivermectin"], on, product="Ivermectin 1% injection", route="SC"
        )

    async def void_event(
        self, event_id: int, reason: str = "Not given after all", **extra: object
    ) -> JsonObject:
        body = {"reason": reason, "lift_withdrawal_acknowledged": True, "scope": "event", **extra}
        answer = await self.client.post(
            f"/api/health/events/{event_id}/void", json=body, headers=self.headers
        )
        assert answer.status_code == 200, answer.text
        found: JsonObject = answer.json()
        return found

    # -- pregnancies --------------------------------------------------------
    async def seller_says(self, doe: int, days: int, **extra: object) -> JsonObject:
        """She was bought in kid: ``days`` days on, by the seller's word."""
        answer = await self.unrecorded_service(
            doe, self.day - timedelta(days=days), **{"confirmed_by": "SELLER_WORD", **extra}
        )
        assert answer.status_code == 201, answer.text
        found: JsonObject = answer.json()
        return found

    async def unrecorded_service(
        self, doe: int, served_on: date, **extra: object
    ) -> httpx.Response:
        body = {
            "doe_id": doe,
            "estimated_service_date": served_on.isoformat(),
            "confirmed_on": self.day.isoformat(),
            **extra,
        }
        return await self.client.post(
            "/api/breeding/unrecorded-service", json=body, headers=self.headers
        )

    async def kids(self, doe: int, *sexes: str) -> list[int]:
        """She kids today through her open pregnancy; her kids' ids."""
        (record_,) = [
            row for row in await self.pregnancies(doe) if row.outcome == "CONFIRMED_PREGNANT"
        ]
        born = await self.client.post(
            "/api/kidding",
            json={
                "breeding_record_id": record_.id,
                "date": self.day.isoformat(),
                "kids": [
                    {"sex": sex, "birth_weight": 2.2, "tag": f"K{doe}-{index}"}
                    for index, sex in enumerate(sexes, start=1)
                ],
            },
            headers=self.headers,
        )
        assert born.status_code == 201, born.text
        async with get_sessionmaker()() as db:
            return sorted(
                (
                    await db.execute(
                        select(Animal.id).where(
                            Animal.dam_id == doe, Animal.date_of_birth == self.day
                        )
                    )
                ).scalars()
            )


async def purge(w: World) -> None:
    """The real retention sweep, 500 days after every duty was finished."""
    earlier = timedelta(days=500)
    async with get_sessionmaker()() as db:
        for column in (Task.completed_at, Task.skipped_at, Task.verified_at):
            await db.execute(
                update(Task)
                .where(Task.farm_id == w.farm_id, column.is_not(None))
                .values({column.key: column - earlier})
            )
        await db.commit()
    settings = Settings(environment="development", s3_bucket="test-bucket")
    async with get_sessionmaker()() as db:
        before = await _finished(db, w)
        await run_retention_sweep(db, settings)
        assert await _finished(db, w) < before, "the purge removed nothing"


async def _finished(db: AsyncSession, w: World) -> int:
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(Task)
                .where(Task.farm_id == w.farm_id, Task.status != "PENDING")
            )
        ).scalar_one()
    )


__all__ = [
    "BOUGHT",
    "FLUKE_POOL",
    "MANGE_KEYS",
    "NOT_SURE_SCAN",
    "OPEN_SCAN",
    "POOL_OK",
    "SKIN_KEYS",
    "VISIT_KEY",
    "Shelf",
    "World",
    "pregnant",
    "purge",
]
