"""quarantine-v2 round B, repair 5: a write leaves nothing to the sweep (IR22,
IR27, IR30).

For some weeks the people of a farm do anything, in any order: they work the
duties, record doses of their own, take records and results back, type results
late, leave goats out, skip, check the goats again, and lose one. After each of
their writes two promises hold:

* **The write settled it all.** The sweep of the same moment makes, moves and
  closes no duty of the settle step and changes no bar or case. (It does close
  the treatment every goat had on an earlier day, and it books the missed
  vaccines a Done, a skip or a mark left to it.)
* **Nothing goes round.** A second sweep changes nothing at all: no duty is made
  and closed again and again.
"""

from __future__ import annotations

import random
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, AnimalBreedingBar, BrucellosisInvestigation, HealthEvent, Task

from .medicine_register_helpers import register_product
from .quarantine_v2_b_helpers import goat_row
from .quarantine_v2_b_world import FLUKE_POOL, MANGE_KEYS, POOL_OK, SKIN_KEYS, Shelf, World
from .quarantine_v2_helpers import listed_on
from .test_quarantine_v2_b_repair5_histories import DRENCHES, FLUKE, TICK_FEVER, _anything
from .type_helpers import JsonObject

Row = tuple[Any, ...]
SIGNS = ("ORF", "LAMENESS", "ITCHY_CRUSTED", "TICKS", "LICE", "PALE")
TREATMENTS = (*SKIN_KEYS, *MANGE_KEYS, TICK_FEVER)
OWN_DOSES = ("fenbendazole", "levamisole", "closantel", "triclabendazole", "pour-on", "injection")
# These give no dose, so the missed vaccines they free are booked by the sweep.
GIVES_NO_DOSE = frozenset({"skip", "leave out", "done"})


class People:
    """A farm where anything is recorded, in any order; what the app refuses
    is simply not written."""

    def __init__(self, w: World, shelf: Shelf, more: Mapping[str, int], rng: random.Random) -> None:
        self.w = w
        self.shelf = shelf
        self.products = {**shelf.ids, **more}
        self.rng = rng
        self.batches: list[int] = []
        self.checks: dict[int, int] = {}

    async def _post(self, path: str, body: JsonObject) -> httpx.Response:
        answer = await self.w.client.post(path, json=body, headers=self.w.headers)
        assert answer.status_code < 500, (path, body, answer.text)
        return answer

    async def goats(self) -> list[Animal]:
        async with get_sessionmaker()() as db:
            query = select(Animal).where(
                Animal.farm_id == self.w.farm_id,
                Animal.status == "ACTIVE",
                Animal.current_bucket == "QUARANTINE",
            )
            return list((await db.execute(query.order_by(Animal.id))).scalars())

    async def anything(self) -> str:
        """One write; what kind it was."""
        kinds: dict[str, tuple[int, Callable[[], Awaitable[None]]]] = {
            "duty": (12, self.duty),
            "dose": (4, self.dose),
            "record taken back": (4, self.take_back),
            "result": (4, self.result),
            "result taken back": (3, self.take_result_back),
            "leave out": (3, self.leave_out),
            "skip": (3, self.skip),
            "check": (2, self.check),
            "death": (1, self.death),
        }
        (kind,) = self.rng.choices(list(kinds), [weight for weight, _do in kinds.values()])
        await kinds[kind][1]()
        return kind

    async def duty(self) -> None:
        due = [task for task in await self.w.tasks() if task.due_date <= self.w.day]
        due = [task for task in due if str(task.title_key).startswith(("quarantine_", "herd_"))]
        if not due:
            return
        task = self.rng.choice(due)
        key = str(task.title_key)
        if key in ("quarantine_deworm", *DRENCHES):
            await self._drench(task)
            return
        if key in TREATMENTS:
            drug = "pour-on" if key in SKIN_KEYS else "injection"
            for goat in listed_on(task) or ([task.animal_id] if task.animal_id else []):
                if self.rng.random() < 0.7:
                    await self._give(goat, drug)
        page = await self.w.client.get(
            "/api/health/test-results", params={"task_id": task.id}, headers=self.w.headers
        )
        if page.status_code == 200:
            await self._sample(task, page.json())

    async def _sample(self, task: Task, page: JsonObject) -> None:
        rows: list[JsonObject] = []
        for ask in page["open_asks"]:
            row: JsonObject = {"animal_id": ask["animal_id"], "kind": ask["kind"]}
            chance = self.rng.random()
            if ask["animal_id"] is None:
                row["pool_animal_ids"] = ask["pool_candidates"][: ask["pool_size"]]
                row["results"] = [FLUKE_POOL if chance < 0.3 else POOL_OK]
                if ask["drench_on"] is not None and ask["drench_on"] <= self.w.day.isoformat():
                    row["taken_before_drench"] = True
            elif chance < 0.15:
                row["no_sample_reason"] = "Not caught"
            elif chance < 0.9:
                row["tests"] = ask["tests"] or ask["choices"][:1]
                if chance < 0.7:
                    row["results"] = [_anything(self.rng, test) for test in row["tests"]]
            else:
                continue
            rows.append(row)
        if rows:
            body = {"task_id": task.id, "sampled_on": self.w.day.isoformat(), "rows": rows}
            await self._post("/api/health/test-results/samples", {**body, "sexes_apart": True})

    async def _drench(self, task: Task) -> None:
        self.w.batch = int(task.purchase_batch_id or 0)
        goats, _left = await self.w.listed(task)
        fluke = str(task.title_key) == FLUKE or bool((task.title_args or {}).get("fluke"))
        drugs = self.shelf.of("triclabendazole") if fluke else self.shelf.four
        later = [goat for goat in goats if self.rng.random() < 0.2]
        dosed = [goat for goat in goats if goat not in later]
        marks = await self.w.cautions(task, dosed, drugs) if dosed else []
        cautions = [{"kind": kind, "animal_id": goat} for kind, goat in marks]
        given = await self.w.drench_these(
            task,
            dosed,
            drugs,
            drench_later_ids=later,
            medicine_cautions_acknowledged=cautions,
        )
        assert given.status_code < 500, given.text

    async def _give(self, goat: int, drug: str) -> None:
        kind = "TREATMENT" if drug in ("pour-on", "injection") else "DEWORMING"
        vet: JsonObject = {}
        if drug == "injection":
            until = self.w.day + timedelta(days=40)
            vet = {"vet_name": "Dr Rao", "prescription_ref": "P-1"}
            vet["withdrawal_until"] = until.isoformat()
        await self.w.own_record(
            goat, [self.products[drug]], kind=kind, recent_dose_acknowledged=True, **vet
        )

    async def dose(self) -> None:
        await self._give(self.rng.choice(await self.goats()).id, self.rng.choice(OWN_DOSES))

    async def take_back(self) -> None:
        async with get_sessionmaker()() as db:
            query = select(HealthEvent.id).where(
                HealthEvent.farm_id == self.w.farm_id, HealthEvent.voided_at.is_(None)
            )
            events = list((await db.execute(query.order_by(HealthEvent.id))).scalars())
        if events:
            body = {"reason": "Not given", "lift_withdrawal_acknowledged": True, "scope": "event"}
            body["ask_again"] = self.rng.random() < 0.7
            await self._post(f"/api/health/events/{self.rng.choice(events)}/void", body)

    async def result(self) -> None:
        shown = await self.w.client.get(
            "/api/health/test-results", params={"waiting": True}, headers=self.w.headers
        )
        samples = shown.json()["samples"]
        if not samples:
            return
        sample = self.rng.choice(samples)
        read = {row["test"] for row in sample["results"] if row["voided_at"] is None}
        said = [_anything(self.rng, test) for test in sample["tests_requested"] if test not in read]
        await self._post(
            f"/api/health/test-results/samples/{sample['id']}/results", {"results": said}
        )

    async def take_result_back(self) -> None:
        goat = self.rng.choice(await self.goats())
        shown = await self.w.client.get(
            "/api/health/test-results", params={"animal_id": goat.id}, headers=self.w.headers
        )
        live = [
            row["id"]
            for sample in shown.json()["samples"]
            for row in sample["results"]
            if row["voided_at"] is None
        ]
        if live:
            path = f"/api/health/test-results/results/{self.rng.choice(live)}/void"
            await self._post(path, {"reason": "Wrong pot"})

    async def leave_out(self) -> None:
        for task in await self.w.tasks(*TREATMENTS):
            goat = self.rng.choice(listed_on(task) or [task.animal_id or 0])
            later = (self.w.day + timedelta(days=self.rng.randint(1, 6))).isoformat()
            again: JsonObject = {"again_on": later} if self.rng.random() < 0.6 else {}
            body = {"animal_ids": [goat], "reason": "Not fit", **again}
            await self._post(f"/api/quarantine/steps/{task.id}/leave-out", body)
            return

    async def skip(self) -> None:
        tasks = [task for task in await self.w.tasks() if _settled(task)]
        if tasks:
            await self.w.skip(self.rng.choice(tasks).id, "The vet decided")

    async def check(self) -> None:
        batch = self.rng.choice(self.batches)
        if batch in self.checks:
            path = f"/api/quarantine/arrival-inspections/{self.checks.pop(batch)}/void"
            await self._post(path, {"reason": "Wrong"})
        here = [goat for goat in await self.goats() if goat.purchase_batch_id == batch]
        if not here:
            return
        rows = [
            goat_row(goat.id, findings=[sign for sign in SIGNS if self.rng.random() < 0.15])
            for goat in here
        ]
        body = {"inspected_on": self.w.day.isoformat(), "footbath_done": True, "sexes_apart": True}
        path = f"/api/quarantine/batches/{batch}/arrival-inspection"
        said = await self._post(path, {**body, "goats": rows})
        if said.status_code == 200:
            self.checks[batch] = int(said.json()["inspection"]["id"])

    async def death(self) -> None:
        goats = await self.goats()
        if len(goats) > 4:
            await self.w.dies(self.rng.choice(goats).id)


def _settled(task: Task) -> bool:
    """A duty the settle step or the drench plan keeps."""
    from app.services.quarantine_wants import OWNED_KEYS

    more = ("quarantine_redrench_counts", "quarantine_count_catch_up", "herd_test_sample")
    return str(task.title_key) in {*OWNED_KEYS, *DRENCHES, *more}


async def _asked(w: World) -> set[Row]:
    """What is asked of whom and when, the bars and the cases."""
    found: set[Row] = {
        (
            task.id,
            task.title_key,
            task.due_date,
            tuple(listed_on(task)),
            repr(sorted((task.title_args or {}).items())),
        )
        for task in await w.tasks()
        if _settled(task)
    }
    async with get_sessionmaker()() as db:
        bars = select(AnimalBreedingBar).where(
            AnimalBreedingBar.farm_id == w.farm_id, AnimalBreedingBar.voided_at.is_(None)
        )
        cases = select(BrucellosisInvestigation).where(
            BrucellosisInvestigation.farm_id == w.farm_id,
            BrucellosisInvestigation.voided_at.is_(None),
        )
        found |= {("bar", bar.animal_id, bar.reason) for bar in (await db.execute(bars)).scalars()}
        found |= {
            ("case", case.animal_id, case.kind, case.status)
            for case in (await db.execute(cases)).scalars()
        }
    return found


async def _treated(w: World, gone: Sequence[Row]) -> set[Row]:
    """Those of these duties the sweep closed because every goat had it."""
    async with get_sessionmaker()() as db:
        query = select(Task).where(Task.id.in_([row[0] for row in gone if len(row) == 5] or [0]))
        closed = {
            task.id
            for task in (await db.execute(query)).scalars()
            if task.status == "DONE" and str(task.title_key) in TREATMENTS
        }
    return {row for row in gone if row[0] in closed}


@pytest.mark.parametrize("seed", [62, 72])
async def test_a_write_leaves_nothing_to_the_sweep(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    """IR22, IR27, IR30."""
    rng = random.Random(f"steady-{seed}")
    w = await World.start(client, monkeypatch)
    more: dict[str, int] = {}
    for name, route, drug, strength in (
        ("pour-on", "TOPICAL", "deltamethrin", 12.5),
        ("injection", "SC", "ivermectin", 10),
    ):
        made = await register_product(
            client, w.headers, f"{drug} {name}", route=route, ingredients=[(drug, strength)]
        )
        more[name] = int(made["id"])
    people = People(w, await w.shelf(), more, rng)
    people.batches.append((await w.buy(3, "F", 24))[0])
    day = 1
    while day <= 40:
        w.at(day)
        if day >= 6 and len(people.batches) == 1:
            people.batches.append((await w.buy(2, "M", 14, purpose="BREEDING_SIRE"))[0])
        await w.sweep()
        for _write in range(3):
            kind = await people.anything()
            left = await _asked(w)
            await w.settle_now()
            found = await _asked(w)
            gone = left - found
            gone -= await _treated(w, sorted(gone, key=repr))
            if kind not in GIVES_NO_DOSE:
                assert (gone, found - left) == (set(), set()), (seed, day, kind)
            assert await w.settle_now() == 0, (seed, day, kind)
        day += rng.randint(1, 3)
