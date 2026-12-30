"""quarantine-v2 round B, repair 5: the one settle step (IR22-IR24, IR30, IR44).

What the shed's goats still need is worked out from the live evidence, so it
does not depend on the order, the day or the number of tries the facts were
entered in; running it again changes nothing; and it costs the same number of
statements whatever the farm's size and history.
"""

from __future__ import annotations

import ast
import os
import random
import re
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from pprint import pformat
from typing import Any

import httpx
import pytest
from sqlalchemy import event, select, update

from app.db import get_engine, get_sessionmaker
from app.models import (
    Animal,
    AnimalBreedingBar,
    AnimalTestResult,
    AnimalTestSample,
    BreedingRecord,
    BrucellosisInvestigation,
    Farm,
    HealthEvent,
    PurchaseBatch,
    Task,
)

from .quarantine_v2_b_helpers import count, goat_row, sample_of
from .quarantine_v2_b_world import BOUGHT, NOT_SURE_SCAN, World
from .quarantine_v2_helpers import listed_on
from .type_helpers import JsonObject

APP = Path(__file__).parents[1] / "app"
LAST_DAY = 40


# ---------------------------------------------------------------------------
# Generated histories (IR22, IR24; RCm11, ECm3, VRm8, RRm13)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Reading:
    """A sample of one goat and what it was read as."""

    goat: str
    kind: str
    test: str
    result: str
    on: int
    read: int
    more: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Dose:
    goat: str
    drugs: tuple[str, ...]
    on: int
    route: str | None = None
    kind: str = "TREATMENT"


@dataclass
class Truth:
    """What really happened in the shed."""

    signs: dict[str, dict[str, object]]
    readings: list[Reading]
    doses: list[Dose]
    dies: tuple[str, int] | None
    skipped: list[tuple[str, str]]


FIRST_LOAD = ("a1", "a2", "a3")
SECOND_LOAD = ("b1", "b2")
FOUR = ("fenbendazole", "levamisole", "ivermectin", "closantel")


def _truth(rng: random.Random) -> Truth:
    """One shed's story: two loads, day 1 and day 6."""
    goats = [*FIRST_LOAD, *SECOND_LOAD]
    came = {goat: 1 if goat in FIRST_LOAD else 6 for goat in goats}
    dies = (rng.choice(["a3", "b2"]), rng.choice([13, 20, 34])) if rng.random() < 0.6 else None
    signs: dict[str, dict[str, object]] = {}
    readings: list[Reading] = []
    doses: list[Dose] = []
    skipped: list[tuple[str, str]] = []

    def here(goat: str, on: int) -> bool:
        return came[goat] <= on and not (dies is not None and dies[0] == goat and on >= dies[1])

    def read(goat: str, kind: str, test: str, result: str, on: int, **more: object) -> None:
        if here(goat, on):
            readings.append(Reading(goat, kind, test, result, on, on + rng.randint(0, 2), more))

    def dose(goat: str, drugs: Sequence[str], on: int, route: str | None = None) -> None:
        if here(goat, on):
            kind = "DEWORMING" if len(drugs) > 1 else "TREATMENT"
            doses.append(Dose(goat, tuple(drugs), on, route, kind))

    lousy = rng.random() < 0.6
    for goat in goats:
        found: list[str] = []
        if rng.random() < 0.35:
            found.append("PALE")
        if lousy and goat in ("a1", "b1") and rng.random() < 0.7:
            found.append(rng.choice(["TICKS", "LICE"]))
        if rng.random() < 0.25:
            found.append("ITCHY_CRUSTED")
        if rng.random() < 0.2:
            found.append("LAMENESS")
        signs[goat] = {"findings": found}
        if rng.random() < 0.2:
            signs[goat]["temperature_c"] = "40.8"
        start = came[goat]
        if ("PALE" in found or "temperature_c" in signs[goat]) and rng.random() < 0.8:
            smear = rng.choice(["POSITIVE", "NEGATIVE"])
            read(goat, "BLOOD_SMEAR", "BLOOD_SMEAR", smear, start + 1)
            if smear == "POSITIVE" and rng.random() < 0.5:
                dose(goat, ["diminazene"], start + 4, "IM")
        elif "PALE" in found and rng.random() < 0.5:
            skipped.append((goat, "quarantine_blood_smear"))
        if "ITCHY_CRUSTED" in found and rng.random() < 0.8:
            scraping = rng.choice(["POSITIVE", "NEGATIVE"])
            read(goat, "SKIN_SCRAPING", "SKIN_SCRAPING", scraping, start + 1)
            if scraping == "POSITIVE" and rng.random() < 0.7:
                dose(goat, ["ivermectin"], start + 4, "SC")
        if rng.random() < 0.9:
            dose(goat, FOUR, start + 3)
    for on, chance in ((8, 0.8), (22, 0.6)):
        if lousy:
            for goat in goats:
                if rng.random() < chance:
                    dose(goat, ["deltamethrin"], on + rng.choice([0, 0, 0, 1]))
    reactor = rng.choice([*goats, "", ""])
    suspect = rng.choice([*FIRST_LOAD, "", ""])
    for goat in goats:
        on = came[goat] + 29
        read(goat, "SERUM", "RBPT", "POSITIVE" if goat == reactor else "NEGATIVE", on)
        read(goat, "JOHNES_FAECES", "JOHNES_PCR", "NEGATIVE", came[goat])
        if goat == reactor and rng.random() < 0.6:
            read(goat, "SERUM", "IELISA", rng.choice(["POSITIVE", "NEGATIVE"]), on + 2)
        if goat == suspect:
            read(goat, "SERUM", "JOHNES_ELISA", "POSITIVE", on)
        if goat in FIRST_LOAD:
            scan = rng.choice(["OPEN", "OPEN", "PREGNANT", "NOT_SURE"])
            more: dict[str, object] = (
                {"gestation_day": rng.choice([60, 75]), "kid_count": 1}
                if scan == "PREGNANT"
                else {}
            )
            read(goat, "PREGNANCY_SCAN", "PREGNANCY_SCAN", scan, on, **more)
            eggs = rng.choice([0, 0, 400])
            read(goat, "FEC", "FEC", "POSITIVE" if eggs else "NEGATIVE", 19, epg=eggs)
    return Truth(signs, readings, doses, dies, skipped)


Step = Callable[[], Awaitable[None]]


class Shed:
    """A shed whose facts are written as rows and then settled, as every route
    does; the arrival check, a death and a skip go through the API."""

    def __init__(self, w: World) -> None:
        self.w = w
        self.ids: dict[str, int] = {}
        self.batches: dict[str, int] = {}
        self.owner = 0
        self.checks: dict[str, JsonObject] = {}

    async def load(self, name: str) -> None:
        names = FIRST_LOAD if name == "a" else SECOND_LOAD
        extra = {} if name == "a" else {"purpose": "BREEDING_SIRE"}
        batch, goats = await self.w.buy(len(names), "F" if name == "a" else "M", 24, **extra)
        self.batches[name] = batch
        self.ids |= dict(zip(names, goats, strict=True))
        async with get_sessionmaker()() as db:
            farm = await db.get_one(Farm, self.w.farm_id)
            self.owner = farm.owner_id
            # The crew ticked the scheduled steps on the day: nothing here is
            # about their forms.
            for task in (
                await db.execute(
                    select(Task).where(
                        Task.purchase_batch_id == batch,
                        Task.status == "PENDING",
                        Task.category != "BUCKET_MOVE",
                        Task.title_key != "quarantine_arrival_inspection",
                    )
                )
            ).scalars():
                task.status = "DONE"
                task.completed_at = task.created_at
            await db.commit()

    async def settle(self, *goats: str) -> None:
        from app.services.quarantine_settle import settle_quarantine

        async with get_sessionmaker()() as db:
            await settle_quarantine(
                db,
                self.w.farm_id,
                day=self.w.day,
                actor_id=self.owner,
                animal_ids=[self.ids[goat] for goat in goats],
                plan="NOTHING",  # the sweeps plan the drenches
            )
            await db.commit()

    async def check(self, name: str, signs: Mapping[str, Mapping[str, object]]) -> None:
        names = FIRST_LOAD if name == "a" else SECOND_LOAD
        there = [goat for goat in names if goat in self.ids]
        self.checks[name] = await self.w.arrival(
            [goat_row(self.ids[goat], **signs[goat]) for goat in there],
            on=self.w.d(1 if name == "a" else 6),
            batch=self.batches[name],
        )

    async def sample(self, reading: Reading) -> int:
        more = dict(reading.more)
        epg = more.pop("epg", None)
        async with get_sessionmaker()() as db:
            row = AnimalTestSample(
                farm_id=self.w.farm_id,
                animal_id=self.ids[reading.goat],
                kind=reading.kind,
                sampled_on=self.w.d(reading.on),
                tests_requested=[reading.test],
                recorded_by_id=self.owner,
            )
            db.add(row)
            await db.flush()
            facts: dict[str, Any] = {"test": reading.test, "result": reading.result, **more}
            if isinstance(epg, int):
                facts = dict(count(epg))
            if reading.kind == "PREGNANCY_SCAN" and reading.result != "NOT_SURE":
                facts["scan_route"] = "TRANSABDOMINAL"
            db.add(
                AnimalTestResult(
                    farm_id=self.w.farm_id,
                    sample_id=row.id,
                    resulted_on=self.w.d(reading.read),
                    recorded_by_id=self.owner,
                    **facts,
                )
            )
            await db.commit()
            sample_id = int(row.id)
        await self.settle(reading.goat)
        return sample_id

    async def dose(self, dose: Dose) -> int:
        given = await self.w.treat(
            self.ids[dose.goat],
            list(dose.drugs),
            self.w.d(dose.on),
            product="+".join(dose.drugs),
            event_type=dose.kind,
            route=dose.route,
        )
        await self.settle(dose.goat)
        return given

    def _row(self, want: Any, names: Mapping[int, str]) -> tuple[Any, ...]:
        """What is asked of whom, from which day."""
        asked = _asked(want.key, want.args)
        goat = names.get(want.animal_id, "shed")
        if asked in _LOOKS.values():
            return (asked, "", goat, None, "")
        variant = re.sub(r":\d+", "", want.variant)
        return (asked, variant, goat, self.w.n(want.due_from), repr(want.args.get("treatment")))

    async def what_is_asked(self) -> dict[str, list[Any]]:
        """The wants of the last settle, the open duties, the bars, the cases
        and the pregnancies, by the goats' names."""
        from app.services import quarantine_settle
        from app.services.quarantine_wants import all_wants as real

        names = {animal_id: goat for goat, animal_id in self.ids.items()}
        seen: list[Any] = []

        def spy(*args: Any, **kwargs: Any) -> Any:
            found = real(*args, **kwargs)
            seen.append(found)
            return found

        self.w.monkeypatch.setattr(quarantine_settle, "all_wants", spy)
        await self.settle()
        self.w.monkeypatch.setattr(quarantine_settle, "all_wants", real)
        wants = sorted(self._row(want, names) for want in seen[-1])
        owed = {(want.key, want.animal_id) for want in seen[-1]}
        duties = sorted(
            {
                (_asked(str(task.title_key), task.title_args or {}), names.get(goat, "shed"))
                for task in await self.w.tasks()
                if task.title_key in _owned_keys()
                for goat in (listed_on(task) or [task.animal_id or 0])
                # A shed treatment also names, until its Done, who had it.
                if "_skin_" not in str(task.title_key) or (task.title_key, goat) in owed
            }
        )
        async with get_sessionmaker()() as db:
            bars = sorted(
                (names[bar.animal_id], bar.reason)
                for bar in (
                    await db.execute(
                        select(AnimalBreedingBar).where(
                            AnimalBreedingBar.farm_id == self.w.farm_id,
                            AnimalBreedingBar.voided_at.is_(None),
                        )
                    )
                ).scalars()
            )
            cases = sorted(
                (names[row.animal_id], row.kind, row.status)
                for row in (
                    await db.execute(
                        select(BrucellosisInvestigation).where(
                            BrucellosisInvestigation.farm_id == self.w.farm_id,
                            BrucellosisInvestigation.voided_at.is_(None),
                        )
                    )
                ).scalars()
            )
            kids = sorted(
                (names[row.doe_id], row.outcome, self.w.n(row.breeding_date))
                for row in (
                    await db.execute(
                        select(BreedingRecord).where(
                            BreedingRecord.farm_id == self.w.farm_id,
                            BreedingRecord.outcome != "UNASSESSED",
                        )
                    )
                ).scalars()
            )
        return {"wants": wants, "duties": duties, "bars": bars, "cases": cases, "in kid": kids}


# A smear or a scraping spoiled by a voided tube is asked again by a duty of its
# own, from the next day: the same ask for this comparison.
_LOOKS: Mapping[str, str] = {
    "BLOOD_SMEAR": "quarantine_blood_smear",
    "SKIN_SCRAPING": "quarantine_skin_scraping",
}


def _asked(key: str, args: Mapping[str, object]) -> str:
    return _LOOKS.get(str(args.get("kind")), key) if key == "quarantine_resample" else key


def _owned_keys() -> frozenset[str]:
    """The duties the evidence makes: the settle step's and the drench plan's."""
    from app.services.quarantine_wants import OWNED_KEYS

    drenches = ("redrench", "fluke_drench", "drench_catch_up", "count_catch_up", "redrench_counts")
    return frozenset({*OWNED_KEYS, "herd_test_sample", *(f"quarantine_{key}" for key in drenches)})


async def _in_date_order(w: World, truth: Truth, shed: Shed | None = None) -> dict[str, list[Any]]:
    """Each fact entered once, on its own day."""
    shed = shed or Shed(w)
    await shed.load("a")
    days: dict[int, list[Step]] = {}

    def at(day: int, step: Step) -> None:
        days.setdefault(day, []).append(step)

    at(1, lambda: shed.check("a", truth.signs))
    at(6, lambda: shed.load("b"))
    at(6, lambda: shed.check("b", truth.signs))
    for reading in truth.readings:
        at(reading.read, lambda reading=reading: _done(shed.sample(reading)))  # type: ignore[misc]
    for dose in truth.doses:
        at(dose.on, lambda dose=dose: _done(shed.dose(dose)))  # type: ignore[misc]
    for goat, key in truth.skipped:
        at(1 if goat in FIRST_LOAD else 6, lambda goat=goat, key=key: _skip(shed, goat, key))  # type: ignore[misc]
    if truth.dies is not None:
        goat, on = truth.dies
        at(on, lambda: shed.w.dies(shed.ids[goat]))
    for day in sorted(days):
        w.at(day)
        for step in days[day]:
            await step()
        await w.sweep(day)
    await w.sweep(LAST_DAY)
    return await shed.what_is_asked()


async def _done(work: Awaitable[object]) -> None:
    await work


async def _skip(shed: Shed, goat: str, key: str) -> None:
    """The owner skips her duty, when it is asked."""
    for task in await shed.w.tasks(key):
        if listed_on(task) == [shed.ids[goat]] or task.animal_id == shed.ids[goat]:
            answer = await shed.w.skip(task.id, "The vet decided")
            assert answer.status_code == 200, answer.text


def _wrong(rng: random.Random, reading: Reading) -> Reading:
    """The same tube read, dated or labelled wrong."""
    flipped = {"POSITIVE": "NEGATIVE", "NEGATIVE": "POSITIVE"}
    mate = rng.choice([goat for goat in FIRST_LOAD if goat != reading.goat])
    choices = [replace(reading, on=reading.on - 1)]
    if reading.result in flipped and reading.kind != "FEC":
        choices.append(replace(reading, result=flipped[reading.result]))
    if reading.goat in FIRST_LOAD:
        choices.append(replace(reading, goat=mate))
    return rng.choice(choices)


async def _in_any_order(w: World, truth: Truth, rng: random.Random) -> dict[str, list[Any]]:
    """The same facts typed late, wrong first, twice, or voided and typed
    again, with sweeps in between."""
    shed = Shed(w)
    await shed.load("a")
    days: dict[int, list[Step]] = {}
    end = LAST_DAY - 1

    def at(day: int, step: Step) -> int:
        days.setdefault(day, []).append(step)
        return day

    def tries(first: int, enter: Callable[[bool], Awaitable[int]], void: Any) -> None:
        """Entered right, or wrong and then right, on days from ``first``."""
        held: list[int] = []

        async def write(wrong: bool) -> None:
            held.append(await enter(wrong))

        async def take_back() -> None:
            await void(held.pop())

        day = first
        for _again in range(rng.choice([0, 0, 1, 1, 2])):
            mistaken = rng.random() < 0.7
            day = at(rng.randint(day, end), lambda wrong=mistaken: write(wrong))  # type: ignore[misc]
            day = at(rng.randint(day, end), take_back)
        at(rng.randint(day, end), lambda: write(False))

    async def void_sample(sample_id: int) -> None:
        async with get_sessionmaker()() as db:
            read = (
                await db.execute(
                    select(AnimalTestResult.id).where(
                        AnimalTestResult.sample_id == sample_id,
                        AnimalTestResult.voided_at.is_(None),
                    )
                )
            ).scalars()
            results = [int(result_id) for result_id in read]
        for result_id in results:
            await w.void_result(result_id)
        await w.void_sample(sample_id)

    async def void_dose(event_id: int) -> None:
        await w.void_event(event_id, "Entered for the wrong day")

    at(6, lambda: shed.load("b"))
    for name, first in (("a", 1), ("b", 6)):
        checked = first
        if rng.random() < 0.6:
            at(first, lambda name=name: shed.check(name, _plain(truth)))  # type: ignore[misc]
            checked = rng.randint(first, 12)
            at(checked, lambda name=name: w.void_check(shed.checks[name]))  # type: ignore[misc]
        at(checked, lambda name=name: shed.check(name, truth.signs))  # type: ignore[misc]
        for goat, key in truth.skipped:
            if (goat in FIRST_LOAD) == (name == "a"):
                at(checked, lambda goat=goat, key=key: _skip(shed, goat, key))  # type: ignore[misc]
        if rng.random() < 0.5:
            again = rng.randint(checked, 12)
            at(again, lambda name=name: w.void_check(shed.checks[name], "A weight mistyped"))  # type: ignore[misc]
            at(again, lambda name=name: shed.check(name, truth.signs))  # type: ignore[misc]
    for reading in truth.readings:
        wrong = _wrong(rng, reading)

        async def sample(mistaken: bool, reading: Reading = reading, wrong: Reading = wrong) -> int:
            return await shed.sample(wrong if mistaken else reading)

        tries(reading.read, sample, void_sample)
    for dose in truth.doses:

        async def give(mistaken: bool, dose: Dose = dose) -> int:
            return await shed.dose(replace(dose, on=dose.on - 1) if mistaken else dose)

        tries(dose.on, give, void_dose)
    if truth.dies is not None:
        goat, on = truth.dies
        days.setdefault(on, []).insert(0, lambda: shed.w.dies(shed.ids[goat]))
    for day in sorted(days):
        w.at(day)
        for step in days[day]:
            await step()
            if rng.random() < 0.2:
                await w.sweep(day)
    await w.sweep(LAST_DAY)
    return await shed.what_is_asked()


def _plain(truth: Truth) -> dict[str, dict[str, object]]:
    """The check typed with every goat healthy."""
    return {goat: {"findings": []} for goat in truth.signs}


@pytest.mark.parametrize("seed", range(int(os.environ.get("SHED_SEEDS", "4"))))
async def test_the_asks_follow_the_facts_not_how_they_were_typed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    """P5-61: the same final facts leave the same wants (what, whom, from which
    day), the same open duties, bars, cases and pregnancies, whether each was
    typed once on its day or late, wrong first, voided and typed again; and
    nothing is open for the goat that died."""
    truth = _truth(random.Random(f"facts-{seed}"))
    plain = await _in_date_order(await World.start(client, monkeypatch), truth)
    other = await World.start(client, monkeypatch, email="second@farm.example")
    mixed = await _in_any_order(other, truth, random.Random(f"typing-{seed}"))
    gone = truth.dies[0] if truth.dies is not None else ""
    for found in (plain, mixed):
        # A dead doe's scan typed late opens no pregnancy (IR41); in time, her
        # death closed the one it had opened.
        found["in kid"] = [row for row in found["in kid"] if row[0] != gone]
    differs = {
        name: (
            [row for row in said if row not in mixed[name]],
            [row for row in mixed[name] if row not in said],
        )
        for name, said in plain.items()
        if mixed[name] != said
    }
    assert not differs, f"seed {seed} (once in order, typed again): {pformat(differs)}"
    assert [row for row in plain["duties"] if row[1] == gone and "johnes" not in row[0]] == []


# ---------------------------------------------------------------------------
# Settling again changes nothing (IR22, VR2)
# ---------------------------------------------------------------------------
async def _rows(w: World) -> list[tuple[Any, ...]]:
    """Every duty, bar, case and pregnancy of the farm, as stored."""
    found: list[tuple[Any, ...]] = []
    async with get_sessionmaker()() as db:
        for model, columns in (
            (Task, ("id", "status", "due_date", "title", "title_args", "skip_reason")),
            (AnimalBreedingBar, ("id", "animal_id", "reason", "voided_at")),
            (BrucellosisInvestigation, ("id", "animal_id", "status", "closed_on", "voided_at")),
            (BreedingRecord, ("id", "outcome", "breeding_date", "expected_kidding_date")),
        ):
            rows = (
                await db.execute(select(model).where(model.farm_id == w.farm_id).order_by(model.id))
            ).scalars()
            found += [(model.__name__, *(getattr(row, name) for name in columns)) for row in rows]
    return found


@pytest.mark.parametrize("seed", [2, 5])
async def test_settling_again_changes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    """P5-62: a second settle writes nothing; three sweeps of one day make no
    duty and close none, also after a drench date was put right; and over
    sixty days with nothing recorded an open duty keeps its id and its day."""
    from app.services.quarantine_settle import settle_quarantine

    w = await World.start(client, monkeypatch)
    shed = Shed(w)
    truth = _truth(random.Random(f"facts-{seed}"))
    await _in_date_order(w, truth, shed)
    await w.sweep(LAST_DAY)
    async with get_sessionmaker()() as db:
        again = await settle_quarantine(db, w.farm_id, day=w.day, actor_id=shed.owner)
        assert again.total == 0, again
        await db.commit()
    before = await _rows(w)
    for _time in range(3):
        await w.sweep(LAST_DAY)
        assert await _rows(w) == before

    drench = next(dose for dose in truth.doses if dose.kind == "DEWORMING")
    async with get_sessionmaker()() as db:
        given = (
            await db.execute(
                select(HealthEvent.id).where(
                    HealthEvent.animal_id == shed.ids[drench.goat],
                    HealthEvent.type == "DEWORMING",
                    HealthEvent.voided_at.is_(None),
                )
            )
        ).scalar_one()
    await w.void_event(int(given), "The day was typed wrong")
    await shed.dose(Dose(drench.goat, drench.drugs, drench.on - 1, drench.route, drench.kind))
    await w.sweep(LAST_DAY)
    settled = await _rows(w)
    for _time in range(2):
        await w.sweep(LAST_DAY)
        assert await _rows(w) == settled

    open_days = await _open_days(w)
    for number in range(LAST_DAY + 4, LAST_DAY + 61, 8):
        await w.sweep(number)
        now = await _open_days(w)
        overdue = {task_id: due for task_id, due in open_days.items() if due <= w.d(number - 8)}
        kept = {task_id: due for task_id, due in now.items() if task_id in overdue}
        assert kept.items() <= overdue.items()
        open_days = now


async def test_a_month_after_the_release_nothing_answered_comes_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR22, IR33: a doe was released with a negative RBPT and with the vet's
    review of her scan done. Her samples are more than 30 days old, the shed is
    empty and her batch mate still has a scan to repeat: no sweep asks her blood
    or that review again, not even for a moment."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, mate) = await w.buy(2, "F", 24)
    await w.seller_says(doe, 60)
    w.at(30)
    seen = await w.visit()
    await w.finish("quarantine_scan_review", goat=doe)
    await w.rest_done()
    w.at(45)
    released = await w.release()
    assert released.status_code == 200, released.text
    w.at(50)
    await w.enter_again(sample_of(seen, mate, "PREGNANCY_SCAN"), NOT_SURE_SCAN)
    keys = ("herd_test_sample", "quarantine_scan_review")
    for number in (62, 62, 63, 64):
        await w.sweep(number)
        hers = [task for task in await w.tasks(*keys, status=None) if task.animal_id == doe]
        assert [(task.title_key, task.status) for task in hers] == [
            ("quarantine_scan_review", "DONE")
        ], number
    assert await w.asked_of(mate, "herd_test_sample") != []


async def _open_days(w: World) -> dict[int, date]:
    return {
        task.id: task.due_date
        for task in await w.tasks(*sorted(_owned_keys()))
        if task.status == "PENDING"
    }


# ---------------------------------------------------------------------------
# What one settle costs (design 2; RCm10, RCm12, VRm11, RRm12)
# ---------------------------------------------------------------------------
@contextmanager
def _counted() -> Iterator[dict[str, int]]:
    """The statements sent and the rows read meanwhile."""
    seen = {"statements": 0, "rows": 0}

    def sent(_conn: Any, cursor: Any, *_rest: Any) -> None:
        seen["statements"] += 1
        seen["rows"] += max(int(cursor.rowcount or 0), 0)

    engine = get_engine().sync_engine
    event.listen(engine, "after_cursor_execute", sent)
    try:
        yield seen
    finally:
        event.remove(engine, "after_cursor_execute", sent)


async def _cost(w: World, *, plan: str = "NOTHING", sweep: bool = False) -> dict[str, int]:
    """What one settle with nothing to write costs."""
    from app.services.quarantine_settle import settle_quarantine

    async with get_sessionmaker()() as db:
        await settle_quarantine(db, w.farm_id, day=w.day)
        await db.commit()
    async with get_sessionmaker()() as db:
        farm = await db.get_one(Farm, w.farm_id)  # every caller holds it already
        with _counted() as seen:
            done = await settle_quarantine(
                db,
                w.farm_id,
                day=w.day,
                plan=plan,  # type: ignore[arg-type]
                sweep=sweep,
            )
        assert (farm.id, done.total) == (w.farm_id, 0)
        await db.commit()
    return seen


async def _bled(w: World, goats: Sequence[int], reactors: int) -> None:
    """Day 30's blood of these goats, the first ``reactors`` of them positive."""
    async with get_sessionmaker()() as db:
        farm = await db.get_one(Farm, w.farm_id)
        rows = [
            AnimalTestSample(
                farm_id=w.farm_id,
                animal_id=goat,
                kind="SERUM",
                sampled_on=w.d(30),
                tests_requested=["RBPT"],
                recorded_by_id=farm.owner_id,
            )
            for goat in goats
        ]
        db.add_all(rows)
        await db.flush()
        db.add_all(
            AnimalTestResult(
                farm_id=w.farm_id,
                sample_id=row.id,
                test="RBPT",
                result="POSITIVE" if place < reactors else "NEGATIVE",
                resulted_on=w.d(30),
                recorded_by_id=farm.owner_id,
            )
            for place, row in enumerate(rows)
        )
        await db.execute(
            update(Task)
            .where(
                Task.farm_id == w.farm_id,
                Task.status == "PENDING",
                Task.category != "BUCKET_MOVE",
            )
            .values(status="DONE", completed_at=Task.created_at)
        )
        await db.commit()


async def _shed_of(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    *,
    goats: int = 12,
    batches: int = 1,
    reactors: int = 1,
) -> World:
    w = await World.start(client, monkeypatch, email=f"{name}@farm.example")
    bought: list[int] = []
    for _batch in range(batches):
        _id, own = await w.buy(goats, "F", 24)
        bought += own
    w.at(31)
    await _bled(w, bought, reactors)
    return w


async def test_a_settle_costs_the_same_whatever_the_shed_holds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-65: 12 or 600 goats, one load or three, one reactor or ten: the same
    number of statements reads and settles them; the drench plan costs no more
    per batch than before the repair."""
    small = await _shed_of(client, monkeypatch, "small")
    base = await _cost(small)
    for name, size in (
        ("goats", {"goats": 600}),
        ("loads", {"batches": 3}),
        ("reactors", {"reactors": 10}),
    ):
        other = await _shed_of(client, monkeypatch, name, **size)
        cost = await _cost(other)
        assert cost["statements"] == base["statements"], (name, base, cost)
        if name == "loads":
            one = (await _cost(small, plan="DOSES"))["statements"] - base["statements"]
            three = (await _cost(other, plan="DOSES"))["statements"] - base["statements"]
            assert (three - one) / 2 <= 110, (one, three)


async def test_finished_years_and_an_idle_farm_cost_nothing_more(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-65 (VR15): three years of loads that have left, with their samples and
    finished duties, add no statement and no rows; the sweep of a farm with
    nothing in quarantine is one statement."""
    w = await _shed_of(client, monkeypatch, "years")
    before = await _cost(w)
    await _finished_years(w)
    after = await _cost(w)
    assert after["statements"] == before["statements"]
    assert after["rows"] == before["rows"], (before, after)
    idle = await World.start(client, monkeypatch, email="idle@farm.example")
    assert (await _cost(idle, sweep=True))["statements"] == 1


async def _finished_years(w: World) -> None:
    """Ten loads of twelve, bought and sold in the three years before."""
    async with get_sessionmaker()() as db:
        farm = await db.get_one(Farm, w.farm_id)
        for load in range(10):
            came = BOUGHT - timedelta(days=1100 - 60 * load)
            batch = PurchaseBatch(
                farm_id=w.farm_id,
                date=came,
                supplier="Market",
                count=12,
                avg_age_months=24,
                sex="F",
            )
            db.add(batch)
            await db.flush()
            goats = [
                Animal(
                    farm_id=w.farm_id,
                    tag_number=f"OLD-{load}-{place}",
                    sex="F",
                    source="PURCHASED",
                    status="SOLD",
                    status_date=came + timedelta(days=200),
                    current_bucket="FOUNDATION",
                    purchase_batch_id=batch.id,
                    purchase_date=came,
                    estimated_dob=came - timedelta(days=700),
                )
                for place in range(12)
            ]
            db.add_all(goats)
            await db.flush()
            for goat in goats:
                sample = AnimalTestSample(
                    farm_id=w.farm_id,
                    animal_id=goat.id,
                    kind="SERUM",
                    sampled_on=came + timedelta(days=30),
                    tests_requested=["RBPT"],
                    recorded_by_id=farm.owner_id,
                )
                db.add(sample)
                await db.flush()
                db.add(
                    AnimalTestResult(
                        farm_id=w.farm_id,
                        sample_id=sample.id,
                        test="RBPT",
                        result="NEGATIVE",
                        resulted_on=came + timedelta(days=31),
                        recorded_by_id=farm.owner_id,
                    )
                )
                db.add(
                    Task(
                        farm_id=w.farm_id,
                        animal_id=goat.id,
                        title="Vet: blood smear",
                        title_key="quarantine_blood_smear",
                        title_args={"animal_ids": [goat.id]},
                        due_date=came + timedelta(days=1),
                        category="QUARANTINE",
                        status="DONE",
                        auto_generated=True,
                        completed_at=datetime.combine(came + timedelta(days=1), time(6)),
                    )
                )
        await db.commit()


# ---------------------------------------------------------------------------
# The rules the source keeps (IR22, IR23, IR30, IR36, IR44)
# ---------------------------------------------------------------------------
# Every route that writes a fact the settle step reads (plan, step 13).
SETTLING_ROUTES: tuple[tuple[str, str], ...] = (
    ("api/test_results.py", "record_samples_route"),
    ("api/test_results.py", "record_results_route"),
    ("api/test_results.py", "void_result_route"),
    ("api/test_results.py", "void_sample_route"),
    ("api/quarantine.py", "arrival_inspection"),
    ("api/quarantine.py", "void_arrival"),
    ("api/quarantine.py", "void_inspection"),
    ("api/quarantine.py", "clear_finding_route"),
    ("api/quarantine.py", "leave_out_route"),
    ("api/tasks.py", "complete"),
    ("api/tasks.py", "skip"),
    ("api/tasks.py", "reject"),
    ("api/health.py", "record_event"),
    ("api/health.py", "void_event"),
    ("api/health.py", "record_fitness_marks"),
    ("api/health.py", "void_fitness_mark_route"),
    ("api/health.py", "recheck_ticks"),
    ("api/health.py", "void_tick_recheck_route"),
    ("api/animals.py", "create_animal"),
    ("api/animals.py", "update_animal"),
    ("api/animals.py", "move_bucket"),
    ("api/animals.py", "change_status"),
    ("api/purchases.py", "create_batch"),
    ("api/kidding.py", "create_kidding"),
    ("api/breeding.py", "create_breeding"),
    ("api/breeding.py", "record_unrecorded_service"),
    ("api/breeding.py", "submit_ultrasound"),
    ("api/breeding.py", "abort_pregnancy"),
    ("api/breeding.py", "correct_estimated_pregnancy"),
    ("services/cadence.py", "ensure_cadence_tasks"),
)
Functions = ast.FunctionDef | ast.AsyncFunctionDef


def _sources() -> dict[str, str]:
    return {
        str(path.relative_to(APP)): path.read_text(encoding="utf-8")
        for path in sorted(APP.rglob("*.py"))
    }


def _functions(text: str) -> dict[str, Functions]:
    return {
        node.name: node
        for node in ast.parse(text).body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }


def _called(node: ast.AST) -> set[str]:
    return {
        func.id if isinstance(func, ast.Name) else func.attr
        for call in ast.walk(node)
        if isinstance(call, ast.Call) and isinstance(func := call.func, ast.Name | ast.Attribute)
    }


def _never_settle(sources: Mapping[str, str]) -> list[tuple[str, str]]:
    """The listed routes from which no call leads to ``settle_quarantine``
    (through their own module's helpers and the void and task services)."""
    shared = {
        name: node
        for module in ("services/health_void.py", "services/quarantine_settle.py")
        for name, node in _functions(sources[module]).items()
    }
    missing: list[tuple[str, str]] = []
    for module, route in SETTLING_ROUTES:
        known = {**shared, **_functions(sources[module])}
        seen: set[str] = set()
        waiting = [route]
        while waiting:
            name = waiting.pop()
            if name in seen or name not in known:
                continue
            seen.add(name)
            waiting += sorted(_called(known[name]))
        if "settle_quarantine" not in seen:
            missing.append((module, route))
    return missing


def test_every_write_the_settle_step_reads_ends_in_it() -> None:
    """P5-69 (IR22); a route that lost its call is caught."""
    sources = _sources()
    assert _never_settle(sources) == []
    planted = {**sources, "api/kidding.py": sources["api/kidding.py"].replace("settle_", "forget_")}
    assert _never_settle(planted) == [("api/kidding.py", "create_kidding")]


def _batch_locks_before_the_ward(sources: Mapping[str, str]) -> list[tuple[str, str]]:
    """The functions that lock a purchase batch's row without the ward's lock
    before it."""
    found: list[tuple[str, str]] = []
    for module, text in sources.items():
        for name, node in _functions(text).items():
            locks = [
                call.lineno
                for call in ast.walk(node)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "with_for_update"
                and re.search(r"select\(PurchaseBatch\b", ast.unparse(call))
            ]
            ward = [
                call.lineno
                for call in ast.walk(node)
                if isinstance(call, ast.Call)
                and re.search(
                    r"^(lock_quarantine|try_lock_quarantine|func\.pg_(try_)?advisory_xact_lock)\(",
                    ast.unparse(call),
                )
            ]
            if locks and not (ward and min(ward) < min(locks)):
                found.append((module, name))
    return found


def test_no_batch_row_is_locked_before_the_ward() -> None:
    """P5-69 (IR36, R89)."""
    sources = _sources()
    assert _batch_locks_before_the_ward(sources) == []
    planted = (
        "async def careless(db):\n"
        "    await db.execute(select(PurchaseBatch.id).with_for_update())\n"
        "    await lock_quarantine(db, 1)\n"
    )
    assert _batch_locks_before_the_ward({"api/x.py": planted}) == [("api/x.py", "careless")]


_EXIT_CODES = re.compile(
    r"[\"'](GROUP_BRUCELLOSIS|SIRE_RBPT_REQUIRED|BRUCELLOSIS_PENDING|JOHNES_PENDING)[\"']"
)


def test_one_module_says_who_may_leave_or_be_bred() -> None:
    """P5-69 (IR30): every caller takes the answer and its code from
    services/exits; nothing else spells one out or tests for a missing
    brucellosis test on its own."""
    sources = _sources()
    assert [module for module, text in sources.items() if _EXIT_CODES.search(text)] == [
        "services/exits.py"
    ]
    gone = ("sire_rbpt_missing_clause", "brucellosis_tests_unfinished", "johnes_tests_unfinished")
    for module, text in sources.items():
        assert not any(name in text for name in gone), module
    readers = {module for module, text in sources.items() if "brucellosis_negative_clause" in text}
    assert readers <= {"services/bars.py", "services/exits.py", "services/quarantine_facts.py"}


def test_one_module_says_which_drugs_a_mark_keeps_from_a_goat() -> None:
    """P5-69 (IR31): the withheld classes are computed in one place, from the
    medicine check's own cautions, and read from the record everywhere else."""
    writers = {
        module
        for module, text in _sources().items()
        if re.search(r"\.withheld_classes\s*=(?!=)", text)
    }
    assert writers <= {"services/drench_exclusions.py", "api/health.py"}


SETTLE_MODULES = (
    "services/quarantine_settle.py",
    "services/quarantine_facts.py",
    "services/quarantine_wants.py",
    "services/quarantine_duties.py",
    "services/quarantine_pregnancy.py",
    "services/quarantine_drench_chains.py",
    "services/quarantine_counts.py",
    "services/test_evidence.py",
    "services/home_herd.py",
    "services/rebreed.py",
    "services/brucellosis_case.py",
    "services/bars.py",
    "services/exits.py",
)


def _clock_reads(text: str) -> list[str]:
    """Reads of the clock other than the time a row was written or closed."""
    tree = ast.parse(text)
    stamps: set[int] = set()
    for node in ast.walk(tree):
        names = (
            [ast.unparse(target) for target in node.targets]
            if isinstance(node, ast.Assign)
            else [node.arg or ""]
            if isinstance(node, ast.keyword)
            else []
        )
        if isinstance(node, ast.Assign | ast.keyword) and all(
            name == "now" or name.endswith("_at") for name in names
        ):
            stamps |= {id(call) for call in ast.walk(node.value)}
    clock = re.compile(r"(date|datetime)\.(today|now|utcnow)|today|utcnow")
    return [
        ast.unparse(call)
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
        and clock.fullmatch(ast.unparse(call.func))
        and id(call) not in stamps
    ]


def test_the_settle_step_never_reads_the_clock() -> None:
    """P5-69 (IR44): its day is the caller's farm day; only the time a row was
    closed or voided is stamped."""
    sources = _sources()
    assert {name: _clock_reads(sources[name]) for name in SETTLE_MODULES} == {
        name: [] for name in SETTLE_MODULES
    }
    planted = "def due(task):\n    task.closed_at = utcnow()\n    return date.today()\n"
    assert _clock_reads(planted) == ["date.today()"]
