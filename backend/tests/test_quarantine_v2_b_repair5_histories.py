"""quarantine-v2 round B, repair 5: a crew that does what the app asks (IR22,
IR25, IR27, IR42).

A shed of two loads (tests/test_quarantine_v2_b_repair5_settle builds its story)
is worked by a crew that answers every duty on its day. For some weeks the
laboratory says anything: positive, inconclusive, unreadable, late; goats are not
caught, results are typed wrong and typed again, a goat dies. Then every answer is
negative. Two promises hold, whatever happened:

* **No dead end.** Whatever the app asks can be done, and once it is, every goat
  that is not barred leaves the shed, may be bred and may be sold. A refusal
  nobody can resolve, or a duty nobody can close, shows here.
* **No unsafe answer.** On every day, an oracle that reads the blood samples and
  the stays in the shed by itself (no service of the app) finds no goat bred or
  sold alive against a brucellosis or Johne's rule, and no treatment the app
  asked for falls too soon after the last.

And a day once settled stays settled: no sweep makes and closes a duty again and
again.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, timedelta
from itertools import pairwise

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import (
    Animal,
    AnimalTestResult,
    AnimalTestSample,
    BucketMove,
    HealthEvent,
    Task,
)
from app.services.exits import breeding_problem, live_exit_problem

from .quarantine_v2_b_helpers import count, lab
from .quarantine_v2_b_world import (
    MANGE_KEYS,
    NOT_SURE_SCAN,
    OPEN_SCAN,
    POOL_OK,
    SKIN_KEYS,
    Shelf,
    World,
    pregnant,
)
from .test_quarantine_v2_b_repair5_settle import LAST_DAY, Shed, _in_date_order, _truth
from .type_helpers import JsonObject

HERD_TEST = "brucellosis_home_herd_test"
FINDING = "quarantine_finding_vet"
TICK_FEVER = "quarantine_tick_fever_treatment"
FLUKE = "quarantine_fluke_drench"
DRENCHES = ("quarantine_redrench", FLUKE, "quarantine_drench_catch_up")
RELEASES = ("quarantine_release", "quarantine_release_males")
SLAUGHTER: JsonObject = {
    "new_status": "CULLED",
    "cull_destination": "LICENSED_SLAUGHTERHOUSE",
    "removal_reference": "DVO/12",
}
# How often a test is positive while the laboratory says anything.
POSITIVE_SHARE = {"IELISA": 0.4, "CFT": 0.4, "RBPT": 0.2, "JOHNES_ELISA": 0.2, "JOHNES_PCR": 0.2}
BRUCELLOSIS = frozenset({"RBPT", "IELISA", "CFT"})


def _negative(test: str) -> JsonObject:
    if test == "PREGNANCY_SCAN":
        return OPEN_SCAN
    return count(0) if test == "FEC" else lab(test, "NEGATIVE")


def _anything(rng: random.Random, test: str) -> JsonObject:
    """One answer of a laboratory that says anything."""
    chance = rng.random()
    if test == "PREGNANCY_SCAN":
        return NOT_SURE_SCAN if chance < 0.2 else pregnant(60, 1) if chance < 0.35 else OPEN_SCAN
    if chance < 0.06:
        return lab(test, "SAMPLE_FAILED")
    if test == "FEC":
        return count(300) if chance < 0.3 else count(0)
    share = 0.06 + POSITIVE_SHARE.get(test, 0.3)
    if chance < share:
        return lab(test, "POSITIVE")
    return lab(test, "INCONCLUSIVE" if chance < share + 0.05 else "NEGATIVE")


class Crew:
    """The people of the farm: they do each duty as the app words it."""

    def __init__(self, w: World, shelf: Shelf, shed: Shed, rng: random.Random) -> None:
        self.w = w
        self.shelf = shelf
        self.batches = dict(shed.batches)
        self.names = {goat: name for name, goat in shed.ids.items()}
        self.rng = rng
        self.noisy = True

    def says(self, test: str) -> JsonObject:
        return _anything(self.rng, test) if self.noisy else _negative(test)

    async def duties(self) -> list[Task]:
        """What the evidence asks, the scheduled steps and the vaccines apart."""
        from app.services.quarantine_wants import OWNED_KEYS

        keys = {*OWNED_KEYS, *DRENCHES, HERD_TEST, "herd_test_sample"}
        keys |= {"quarantine_redrench_counts", "quarantine_count_catch_up"}
        return await self.w.tasks(*sorted(keys))

    async def day(self) -> None:
        """One day's work: the laboratory's answers, then every duty due."""
        await self._results()
        for _round in range(6):
            acted = False
            for task in await self.duties():
                still = {row.id for row in await self.duties()}
                if task.due_date <= self.w.day and task.id in still:
                    acted |= await self._do(task)
            if not acted:
                return
        raise AssertionError(f"day {self.w.n(self.w.day)}: the same duties again and again")

    async def _results(self) -> None:
        """Results still awaited are typed, some of them days later."""
        shown = await self.w.client.get(
            "/api/health/test-results", params={"waiting": True}, headers=self.w.headers
        )
        for sample in shown.json()["samples"]:
            if self.noisy and self.rng.random() < 0.6:
                continue
            read = {row["test"] for row in sample["results"] if row["voided_at"] is None}
            missing = [test for test in sample["tests_requested"] if test not in read]
            await self.w.results(int(sample["id"]), [self.says(test) for test in missing])

    async def _do(self, task: Task) -> bool:
        key = str(task.title_key)
        if key in (*SKIN_KEYS, *MANGE_KEYS, TICK_FEVER):
            return await self._treat(task, key)
        if key in DRENCHES:
            return await self._drench(task, key)
        if key == FINDING:
            return await self._clear(task)
        page = await self.w.client.get(
            "/api/health/test-results", params={"task_id": task.id}, headers=self.w.headers
        )
        if page.status_code == 200:
            return await self._sample(task, page.json())
        tapped = await self.w.done(task.id)
        assert tapped.status_code == 200, (key, tapped.text)
        return True

    async def _sample(self, task: Task, page: JsonObject) -> bool:
        rows: list[JsonObject] = []
        for ask in page["open_asks"]:
            row: JsonObject = {"animal_id": ask["animal_id"], "kind": ask["kind"]}
            tests = ask["tests"] or ask["choices"][:1]
            if ask["animal_id"] is None:
                row["pool_animal_ids"] = ask["pool_candidates"][: ask["pool_size"]]
                row["results"] = [POOL_OK]
            elif self.noisy and self.rng.random() < 0.06:
                row["no_sample_reason"] = "Not caught"
            else:
                row |= {"tests": tests, "results": [self.says(test) for test in tests]}
            rows.append(row)
        if rows:
            await self.w.samples(task.id, rows)
        # An empty list waits for the sweep (a home herd with nobody to bleed).
        assert rows or task.title_key == HERD_TEST, (task.title_key, page)
        return bool(rows)

    async def _treat(self, task: Task, key: str) -> bool:
        """The goats the refusal names, those whose day has come; then Done."""
        tapped = await self.w.done(task.id)
        if tapped.status_code == 200:
            return True
        said = tapped.json()["params"]
        due = {
            tag
            for tag, first in zip(said["tags"], said["need_from"], strict=True)
            if first <= self.w.day.isoformat()
        }
        for goat in self.names:
            if (await self.w.goat(goat)).tag_number not in due:
                continue
            if key in SKIN_KEYS:
                await self.w.pour_on(goat)
            elif key in MANGE_KEYS:
                await self.w.inject(goat)
            else:
                await self.w.treat(goat, ["diminazene"], product="Berenil", route="IM")
        return (await self.w.done(task.id)).status_code == 200

    async def _drench(self, task: Task, key: str) -> bool:
        self.w.batch = int(task.purchase_batch_id or 0)
        goats, _left = await self.w.listed(task)
        fluke = key == FLUKE or bool((task.title_args or {}).get("fluke"))
        drugs = self.shelf.of("triclabendazole") if fluke else self.shelf.four
        given = await self.w.drench_these(task, goats, drugs)
        assert given.status_code == 201, given.text
        return True

    async def _clear(self, task: Task) -> bool:
        found = False
        for batch in self.batches.values():
            for goat in (await self.w.batch_page(batch))["goats"]:
                for finding in goat["findings"]:
                    waits = finding["needs_clearance"] and finding["cleared_on"] is None
                    if goat["animal_id"] == task.animal_id and waits:
                        await self.w.clear(finding["id"])
                        found = True
        return found

    async def mistake(self) -> None:
        """A goat dies, or a result typed wrong is taken back and typed again."""
        goat = self.rng.choice(list(self.names))
        if (await self.w.goat(goat)).status != "ACTIVE":
            return
        if self.rng.random() < 0.15:
            await self.w.dies(goat)
            return
        shown = await self.w.client.get(
            "/api/health/test-results", params={"animal_id": goat}, headers=self.w.headers
        )
        typed = [
            (sample["id"], row)
            for sample in shown.json()["samples"]
            for row in sample["results"]
            if row["voided_at"] is None
        ]
        if typed:
            sample_id, row = self.rng.choice(typed)
            await self.w.void_result(int(row["id"]))
            if self.rng.random() < 0.8:
                await self.w.results(int(sample_id), [self.says(str(row["test"]))])

    async def send_out(self) -> None:
        """A barred goat goes to the licensed slaughterhouse once her medicines
        let her, or is put down while slaughter is not lawful; a batch whose steps
        are done is released."""
        for goat in self.names:
            if (await self.w.goat(goat)).status == "ACTIVE" and await self.w.bars(goat):
                gone = await self.w.exit(goat, SLAUGHTER)
                if gone.status_code != 200 and "pregnant" in gone.text:
                    await self.w.dies(goat)
        if (self.w.n(self.w.day) or 0) < 53:
            return
        for batch in self.batches.values():
            for release in await self.w.tasks(*RELEASES):
                if release.purchase_batch_id == batch:
                    await _vaccines_given(batch)
                    await self.w.done(release.id)


async def _vaccines_given(batch: int) -> None:
    """The missed vaccines are not this test's."""
    async with get_sessionmaker()() as db:
        for task in (
            await db.execute(
                select(Task).where(
                    Task.purchase_batch_id == batch,
                    Task.status == "PENDING",
                    Task.category == "VACCINE",
                )
            )
        ).scalars():
            task.status, task.completed_at = "DONE", task.created_at
        await db.commit()


# ---------------------------------------------------------------------------
# The oracle: the rules read from the rows, by none of the app's services
# ---------------------------------------------------------------------------
Stay = tuple[date, date | None]
Tube = tuple[date, frozenset[str], dict[str, str]]


def _stays(goat: Animal, moves: Sequence[BucketMove]) -> list[Stay]:
    found: list[Stay] = []
    since = goat.purchase_date
    for move in moves:
        if move.to_bucket == "QUARANTINE":
            since = since or move.effective_date
        elif move.from_bucket == "QUARANTINE" and since is not None:
            found.append((since, move.effective_date))
            since = None
    if since is not None:
        found.append((since, goat.status_date if goat.status != "ACTIVE" else None))
    return found


def _blood(tubes: Sequence[Tube]) -> tuple[str, list[date]]:
    """(her brucellosis state, the days her blood was negative)."""
    unread = confirmed = False
    reacted: date | None = None
    cleared_by: list[date] = []
    negative: list[date] = []
    for on, asked, said in tubes:
        if not asked & BRUCELLOSIS:
            continue
        unread |= not asked & BRUCELLOSIS <= set(said)
        read = [said[test] for test in ("IELISA", "CFT") if said.get(test, "") not in FAILED]
        confirmed |= "POSITIVE" in read
        if said.get("RBPT") in ("POSITIVE", "INCONCLUSIVE") or "INCONCLUSIVE" in read:
            reacted = reacted or on
            if "INCONCLUSIVE" in read:
                cleared_by = []
        if read and set(read) == {"NEGATIVE"}:
            negative.append(on)
            cleared_by += [on] if reacted is not None else []
        elif not read and said.get("RBPT") == "NEGATIVE":
            negative.append(on)
    twice = any(later >= first + timedelta(days=30) for first in cleared_by for later in cleared_by)
    if confirmed:
        return "confirmed", negative
    if reacted is not None and not twice:
        return "a reactor", negative
    return ("at the laboratory" if unread else ""), negative


FAILED = frozenset({"", "SAMPLE_FAILED"})


async def _unsafe(w: World, names: dict[int, str]) -> list[tuple[str, str, list[str]]]:
    """Each goat the app would let be bred or sold alive against a rule."""
    from app.services.bars import open_investigation, slaughter_only

    found: list[tuple[str, str, list[str]]] = []
    async with get_sessionmaker()() as db:
        goats = {
            goat.id: goat
            for goat in (
                await db.execute(select(Animal).where(Animal.id.in_(sorted(names))))
            ).scalars()
        }
        moves: dict[int, list[BucketMove]] = defaultdict(list)
        for move in (
            await db.execute(
                select(BucketMove)
                .where(BucketMove.animal_id.in_(sorted(names)))
                .order_by(BucketMove.effective_date, BucketMove.id)
            )
        ).scalars():
            moves[move.animal_id].append(move)
        said: dict[int, dict[str, str]] = defaultdict(dict)
        for result in (
            await db.execute(select(AnimalTestResult).where(AnimalTestResult.voided_at.is_(None)))
        ).scalars():
            said[result.sample_id][result.test] = result.result
        tubes: dict[int, list[Tube]] = defaultdict(list)
        for sample in (
            await db.execute(
                select(AnimalTestSample)
                .where(
                    AnimalTestSample.animal_id.in_(sorted(names)),
                    AnimalTestSample.voided_at.is_(None),
                    AnimalTestSample.no_sample_reason.is_(None),
                )
                .order_by(AnimalTestSample.sampled_on, AnimalTestSample.id)
            )
        ).scalars():
            asked = frozenset(sample.tests_requested or ())
            tubes[sample.animal_id or 0].append((sample.sampled_on, asked, said[sample.id]))
        blood = {goat: _blood(tubes[goat]) for goat in names}
        stays = {goat: _stays(row, moves[goat]) for goat, row in goats.items()}
        for goat, row in goats.items():
            if row.status != "ACTIVE":
                continue
            state, negative = blood[goat]
            why = [state] if state else []
            for _on, asked, read in tubes[goat]:
                if read.get("JOHNES_PCR") == "POSITIVE":
                    why.append("a Johne's positive")
                if any("JOHNES" in test and test not in read for test in asked):
                    why.append("Johne's at the laboratory")
            alive = (
                await live_exit_problem(db, row, w.day) is None
                and await slaughter_only(db, row) is None
                and await open_investigation(db, w.farm_id, goat) is None
            )
            if alive and why:
                found.append((names[goat], "sold alive", why))
            why += [] if negative else ["never negative"]
            for mate, (hers, _days) in blood.items():
                shared = [
                    min(end or date.max, out or date.max)
                    for start, end in stays[goat]
                    for came, out in stays[mate]
                    if start <= (out or date.max) and came <= (end or date.max)
                ]
                if mate == goat or not hers or not shared:
                    continue
                last = max(shared)
                if last == date.max or not any(on >= last + timedelta(days=30) for on in negative):
                    why.append(f"beside {names[mate]}: {hers}")
            if why and await breeding_problem(db, row) is None:
                found.append((names[goat], "bred", why))
    return found


async def _too_soon(w: World, names: dict[int, str]) -> list[tuple[str, str, int]]:
    """The treatments given on a duty under the gap after the one before."""
    gaps = {"deltamethrin": 14, "closantel": 21, "triclabendazole": 21}
    found: list[tuple[str, str, int]] = []
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthEvent)
                .where(HealthEvent.animal_id.in_(sorted(names)), HealthEvent.voided_at.is_(None))
                .order_by(HealthEvent.date, HealthEvent.id)
            )
        ).scalars()
        given: dict[tuple[int, str], list[date]] = defaultdict(list)
        for row in rows:
            drugs = set(row.substances or ())
            for drug in [
                *(drugs & set(gaps)),
                *(["a mange injection"] if drugs == {"ivermectin"} else []),
            ]:
                given[(row.animal_id or 0, drug)].append(row.date)
    for (goat, drug), days in given.items():
        for before, after in pairwise(days):
            if after > w.d(LAST_DAY) and (after - before).days < gaps.get(drug, 14):
                found.append((names[goat], drug, (after - before).days))
    return found


@pytest.mark.parametrize("seed", [4, 117])
async def test_a_crew_that_does_what_is_asked_gets_every_healthy_goat_out(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    """See the module docstring. The seed is the shed's story and the crew's luck."""
    w = await World.start(client, monkeypatch)
    shelf = await w.shelf()
    shed = Shed(w)
    await _in_date_order(w, _truth(random.Random(f"facts-{seed}")), shed)
    crew = Crew(w, shelf, shed, random.Random(f"crew-{seed}"))
    number = LAST_DAY
    while number < LAST_DAY + 260:
        crew.noisy = number < LAST_DAY + 30
        open_days = [w.n(task.due_date) or 0 for task in await crew.duties()]
        number = number + 1 if crew.noisy else max(number + 1, min([*open_days, number + 9]))
        await w.sweep(number)
        if crew.noisy and crew.rng.random() < 0.15:
            await crew.mistake()
        await crew.day()
        assert await _unsafe(w, crew.names) == [], f"day {number}"
        await crew.send_out()
        await w.settle_now()
        assert await w.settle_now() == 0, f"day {number}: the same duty again and again"
        if not (crew.noisy or await crew.duties() or await w.tasks(*RELEASES)):
            break
    assert await _too_soon(w, crew.names) == []
    left = [(str(task.title_key), w.n(task.due_date)) for task in await crew.duties()]
    assert (left, await w.tasks(*RELEASES)) == ([], []), f"day {number}"
    async with get_sessionmaker()() as db:
        for goat, name in crew.names.items():
            row = await db.get_one(Animal, goat)
            if row.status == "ACTIVE":
                assert row.current_bucket != "QUARANTINE", name
                assert await breeding_problem(db, row) is None, name
                assert await live_exit_problem(db, row, w.day) is None, name
