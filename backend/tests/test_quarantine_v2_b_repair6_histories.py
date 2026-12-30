"""Repair 6 of quarantine-v2 round B: whatever the crew does with the shed's skin
treatment, one goat never moves another's (R58, IR22, IR24, IR25).

A load with lice is treated by a crew that dips a few goats today and the rest
later, leaves one out for good or puts her off to a day, types a dose late, and
voids one it never gave. An oracle that reads only the doses on record and the
crew's own words checks every goat after every step:

* at most one duty asks her, and none a third time;
* with one treatment she is asked her second, never under 14 days after her last
  dose, and by day 21 after her first (later only on the day somebody put her
  off to, after a dose given too early, or from the day a dose was voided);
* put off, she is asked on her day; left out of the first treatment, only at the
  shed's repeat; left out of that too, no more.

Then the crew does all it is asked, and no duty is left that nobody can close.
"""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import HealthEvent, Task

from .quarantine_v2_b_helpers import goat_row
from .quarantine_v2_b_world import SKIN_KEYS, World
from .quarantine_v2_helpers import listed_on

FIRST = SKIN_KEYS[0]
WILD_UNTIL, LAST_DAY = 32, 62


@dataclass(frozen=True)
class Said:
    """One word about a goat: left out of the treatment of ``key``, or put off to
    farm day ``until``."""

    key: str
    on: int
    until: int | None = None


@dataclass
class Crew:
    w: World
    rng: random.Random
    words: dict[int, list[Said]] = field(default_factory=lambda: defaultdict(list))
    voided_on: dict[int, int] = field(default_factory=dict)
    story: list[str] = field(default_factory=list)

    @property
    def day(self) -> int:
        return int(self.w.n(self.w.day) or 0)

    def tell(self, *words: object) -> None:
        self.story.append(" ".join(["day", str(self.day), *map(str, words)]))

    async def doses(self) -> dict[int, list[tuple[int, int]]]:
        """{goat: her live doses, (farm day, record id)}."""
        found: dict[int, list[tuple[int, int]]] = defaultdict(list)
        async with get_sessionmaker()() as db:
            for event_id, goat, on in await db.execute(
                select(HealthEvent.id, HealthEvent.animal_id, HealthEvent.date)
                .where(HealthEvent.type == "TREATMENT", HealthEvent.voided_at.is_(None))
                .order_by(HealthEvent.date, HealthEvent.id)
            ):
                found[int(goat)].append((int(self.w.n(on) or 0), int(event_id)))
        return found

    @staticmethod
    def left_out(duty: Task) -> set[int]:
        rows = (duty.title_args or {}).get("left_out") or []
        return {int(row["animal_id"]) for row in rows if not row.get("again_on")}

    def still(self, duty: Task, doses: dict[int, list[tuple[int, int]]]) -> list[int]:
        """The goats this duty still asks: named, not left out, and with no dose
        from the day a dose of hers counts."""
        counts = (duty.title_args or {}).get("counts_from") or {}
        out = self.left_out(duty)
        asked = []
        for goat in listed_on(duty):
            floor = self.w.n(date.fromisoformat(counts[str(goat)])) if str(goat) in counts else 1
            if goat not in out and all(day < (floor or 1) for day, _event in doses[goat]):
                asked.append(goat)
        return asked

    async def check(self) -> None:
        """Every goat, against the doses on record and the crew's last word."""
        doses = await self.doses()
        asks: dict[int, list[tuple[str, int]]] = defaultdict(list)
        for duty in await self.w.tasks(*SKIN_KEYS):
            for goat in self.still(duty, doses):
                asks[goat].append((str(duty.title_key), int(self.w.n(duty.due_date) or 0)))
        for goat in self.w.goats:
            given = [day for day, _event in doses[goat]]
            both = any(day >= given[0] + 14 for day in given)
            # Once treated, only what was said since about her second counts.
            words = [
                word
                for word in self.words[goat]
                if not given or (word.key != FIRST and word.on >= given[0])
            ]
            said, asked = (words[-1] if words else None), asks[goat]
            facts = f"goat {goat}: doses {given}, asked {asked}, {said}\n" + "\n".join(self.story)
            assert len(asked) <= 1, facts
            since_void = self.voided_on.get(goat, 0)
            over = said is not None and said.until is None and said.key != FIRST
            if both or over:
                assert not asked, facts
            elif given:
                assert asked and asked[0][1] >= given[-1] + 14, facts
                put_off = said.until if said and said.until is not None else 0
                assert asked[0][1] <= max(given[-1] + 21, put_off, since_void), facts
            elif said is None:
                assert asked, facts
            elif said.until is not None:
                assert asked and (asked[0][1] >= said.until or self.day >= said.until), facts
                assert asked[0][1] <= max(said.until, since_void), facts
            elif asked:
                assert asked[0][0] != FIRST, facts

    async def speak(self, duty: Task, goat: int) -> None:
        """Somebody leaves her out of this treatment, or puts her off."""
        until = self.day + self.rng.choice([1, 2, 3, 5, 8, 13]) if self.rng.random() < 0.5 else None
        extra = {} if until is None else {"again_on": self.w.d(until).isoformat()}
        answer = await self.w.leave_out(duty.id, [goat], "The vet's word", **extra)
        assert answer.status_code == 200, answer.text
        self.words[goat].append(Said(str(duty.title_key), self.day, until))
        self.tell("goat", goat, "left out" if until is None else f"put off to day {until}")

    async def dip(self, goats: list[int], on: int) -> None:
        await self.w.pour_on(*goats, on=self.w.d(on))
        await self.w.settle_now()
        self.tell("dipped", goats, "" if on == self.day else f"on day {on}, typed today")

    async def work(self, *, wild: bool) -> None:
        """The duties of today, each checked after every step."""
        for duty in await self.w.tasks(*SKIN_KEYS):
            if (self.w.n(duty.due_date) or 0) > self.day:
                continue
            asked = self.still(duty, await self.doses())
            if wild and asked and self.rng.random() < 0.25:
                await self.speak(duty, asked.pop(self.rng.randrange(len(asked))))
                await self.check()
            if wild and self.rng.random() < 0.35:
                asked = sorted(self.rng.sample(asked, self.rng.randint(0, len(asked))))
            if asked:
                await self.dip(asked, self.day)
                await self.check()
            if any(task.id == duty.id for task in await self.w.tasks(*SKIN_KEYS)):
                await self.w.done(duty.id)
                await self.check()

    async def mistakes(self) -> None:
        """A dose never given is voided; one given days ago is typed today."""
        doses = await self.doses()
        given = [(goat, event) for goat, rows in doses.items() for _day, event in rows]
        if given and self.rng.random() < 0.08:
            goat, event = self.rng.choice(given)
            await self.w.void_event(event, "Never given")
            self.voided_on[goat] = self.day + 1
            self.tell("voided a dose of goat", goat)
        if self.rng.random() < 0.08:
            goat, on = self.rng.choice(self.w.goats), max(1, self.day - self.rng.randint(1, 5))
            if all(abs(day - on) >= 3 for day, _event in doses[goat]):
                await self.dip([goat], on)


@pytest.mark.parametrize("seed", [2, 5, 9])
async def test_one_goats_treatment_never_moves_anothers(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    """RB6-08: random crews of one load."""
    rng = random.Random(seed)
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(rng.randint(3, 6), "F", 18)
    await w.arrival([goat_row(goats[0], findings=["LICE"]), *(goat_row(g) for g in goats[1:])])
    crew = Crew(w, rng)
    for day in range(1, LAST_DAY + 1):
        w.at(day)
        await w.settle_now()
        assert await w.settle_now() == 0, crew.story
        await crew.check()
        wild = day < WILD_UNTIL
        if not wild or rng.random() < 0.6:
            await crew.work(wild=wild)
        if wild:
            await crew.mistakes()
            await crew.check()
    assert await w.asked(*SKIN_KEYS) == [], crew.story
