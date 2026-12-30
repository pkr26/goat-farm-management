"""Repair 7 of quarantine-v2 round B: whatever the crew does, the shed's dip is asked
of the right goats, once, with the right drug (R58, R60, IR22, IR25).

Random crews dip a load with ticks, some goats today and the rest later; they leave
goats out, put them off and take them back; they count the ticks again, and often
the drug has failed; a clean load joins, a doe kids in the shed, a dip or a recount
is voided. An oracle that reads only the doses and tick checks on record, and the
crew's own words, checks every goat after every step:

* at most one duty asks her, of the shed's own or a tick re-treat;
* never while she is left out, but for the repeat, which says so; put off, not
  before her day;
* never within 14 days of her last dose that worked;
* when the ticks survived her last dose, one duty asks her again;
* the duty's words, its form and the farm's next drug agree, and a duty that asks
  nobody only waits for its Done;
* settled once more, nothing changes.

Then the crew does all it is asked, and no duty is left.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, Task, TickCheck
from app.models import medicine_reference as ref
from app.services.quarantine_settle import settle_quarantine

from .quarantine_v2_b_helpers import goat_row
from .quarantine_v2_b_ticks import RETREAT, Shed, asks
from .quarantine_v2_b_world import SKIN_KEYS, World

FIRST, REPEAT = SKIN_KEYS[0], SKIN_KEYS[1]
WILD_UNTIL, LAST_DAY = 18, 54
# What the crew buys: the farm's drug, then the ones the vet names, in turn.
VETS_DRUGS = ("fipronil", "diazinon", "phoxim", "malathion")


@dataclass(frozen=True)
class Said:
    """One word about a goat, on the duty of ``key`` whose doses count from
    ``counts``: left out, or put off to farm day ``until``."""

    key: str
    on: int
    counts: int
    until: int | None = None

    def overtaken(self, dose: int) -> bool:
        return dose > self.on or (dose == self.on and dose >= self.counts)


@dataclass
class Record:
    """The shed as the raw rows tell it."""

    here: list[int]
    # {goat: (farm day, the ticks survived it), oldest first}
    doses: dict[int, list[tuple[int, bool]]]
    drug: str


@dataclass
class Crew:
    w: World
    rng: random.Random
    fails: float
    shed: Shed
    words: dict[int, list[Said]] = field(default_factory=lambda: defaultdict(list))
    given: list[tuple[int, str]] = field(default_factory=list)
    story: list[str] = field(default_factory=list)

    @property
    def day(self) -> int:
        return self.number(self.w.day)

    def number(self, day: date) -> int:
        return int(self.w.n(day) or 0)

    def tell(self, *words: object) -> None:
        self.story.append(" ".join(["day", str(self.day), *map(str, words)]))

    # -- what the rows say ----------------------------------------------------
    async def read(self) -> Record:
        async with get_sessionmaker()() as db:
            goats = {goat.id: goat for goat in (await db.execute(select(Animal))).scalars()}
            checks = [
                check
                for check in (await db.execute(select(TickCheck))).scalars()
                if check.voided_at is None
            ]
            events = list(
                (
                    await db.execute(
                        select(HealthEvent)
                        .where(HealthEvent.type == "TREATMENT", HealthEvent.voided_at.is_(None))
                        .order_by(HealthEvent.date, HealthEvent.id)
                    )
                ).scalars()
            )
        doses: dict[int, list[tuple[int, bool]]] = defaultdict(list)
        for event in events:
            goat = event.animal_id
            assert goat is not None
            classes = set(ref.acaricide_classes_of(event.substances or ()))
            load = goats[goat].purchase_batch_id
            own = [
                check
                for check in checks
                if check.entry_id == event.entry_id and check.answer in ref.RECHECKED_TICK_ANSWERS
            ]
            # Without a recheck of its own, a dip is judged by the shed's of the day
            # before, of that day or of the next.
            judged = own or [
                check
                for check in checks
                if abs((check.treated_on - event.date).days) <= 1
                and classes & set(check.classes)
                and (check.bucket == "QUARANTINE" or check.purchase_batch_id == load)
            ]
            survived = any(check.result == "FAILED" for check in judged)
            doses[goat].append((self.number(event.date), survived))
        failed = {name for check in checks if check.result == "FAILED" for name in check.classes}
        here = [
            goat.id
            for goat in goats.values()
            if goat.status == "ACTIVE" and goat.current_bucket == "QUARANTINE"
        ]
        return Record(sorted(here), doses, ref.farm_tick_drug(failed))

    async def asked_by(self, duty: Task) -> list[int]:
        """Who a duty asks for: a tick re-treat names nobody, its form does."""
        if duty.title_key != RETREAT:
            return asks(duty)
        return [int(goat) for goat in (await self.shed.form(duty.id))["target_animal_ids"]]

    # -- the oracle -------------------------------------------------------------
    async def check(self, *, forms: bool = False) -> None:
        async with get_sessionmaker()() as db:
            again = await settle_quarantine(db, self.w.farm_id, day=self.w.day)
            await db.commit()
        assert again.total == 0, "\n".join(["settled twice", *self.story])
        now = await self.read()
        asked: dict[int, list[tuple[Task, int]]] = defaultdict(list)
        for duty in await self.w.tasks(*SKIN_KEYS, RETREAT):
            args = duty.title_args or {}
            who = await self.asked_by(duty)
            facts = "\n".join([f"{duty.id} {duty.title} {args}", *self.story])
            assert who or args.get("treated_ids"), facts
            if forms and duty.title_key != RETREAT:
                assert (await self.shed.form(duty.id))["target_animal_ids"] == who, facts
            if now.drug != "PYRETHROID":
                assert args.get("next") == now.drug, facts
            for goat in who:
                asked[goat].append((duty, self.number(duty.due_date)))
        for goat in now.here:
            self.judge(goat, now.doses[goat], asked[goat])

    def judge(
        self, goat: int, doses: list[tuple[int, bool]], asked: list[tuple[Task, int]]
    ) -> None:
        said = self.words[goat][-1] if self.words[goat] else None
        if said is not None and any(said.overtaken(day) for day, _survived in doses):
            said = None
        named = [(duty.id, duty.title_key, due) for duty, due in asked]
        facts = "\n".join([f"goat {goat}: doses {doses}, asked {named}, {said}", *self.story])
        assert len(asked) <= 1, facts
        worked = [day for day, survived in doses if not survived]
        if asked and worked:
            assert max(asked[0][1], self.day) >= worked[-1] + 14, facts
        if said is not None and said.until is None:
            before = [
                row["animal_id"]
                for duty, _due in asked
                for row in (duty.title_args or {}).get("left_out_before", [])
            ]
            assert not asked or (said.key == FIRST and goat in before), facts
        elif said is not None and said.until is not None:
            assert asked and max(asked[0][1], self.day) >= said.until, facts
        elif doses and doses[-1][1]:
            assert asked, facts

    # -- the crew ---------------------------------------------------------------
    async def speak(self, duty: Task, goat: int, until: int | None) -> None:
        extra = {} if until is None else {"again_on": self.w.d(until).isoformat()}
        saved = await self.w.leave_out(duty.id, [goat], "The vet's word", **extra)
        assert saved.status_code == 200, saved.text
        counts = date.fromisoformat((duty.title_args or {})["counts_from"][str(goat)])
        self.words[goat].append(Said(str(duty.title_key), self.day, self.number(counts), until))
        self.tell("goat", goat, "left out" if until is None else f"put off to day {until}")
        await self.check()

    async def take_back(self) -> None:
        for row in (await self.w.batch_page())["left_out"]:
            if self.rng.random() < 0.2:
                goat, until = int(row["animal_id"]), self.day + self.rng.choice([0, 0, 3])
                saved = await self.w.leave_out(
                    row["task_id"], [goat], "A mistake", again_on=self.w.d(until).isoformat()
                )
                assert saved.status_code == 200, saved.text
                last = self.words[goat][-1]
                self.words[goat].append(Said(last.key, self.day, last.counts, until))
                self.tell("goat", goat, f"taken back from day {until}")
                await self.check()

    async def dip(self, goats: Sequence[int]) -> None:
        """Given as a duty asks it: a dose within 14 days of one that worked would
        be refused."""
        drug = {"PYRETHROID": "deltamethrin", "AMITRAZ": "amitraz"}.get((await self.read()).drug)
        lately = {name for day, name in self.given if day >= self.day - 8}
        name = drug or next(name for name in VETS_DRUGS if name not in lately)
        test = self.rng.random() < 0.15 and len(goats) <= 10
        await self.shed.dip(goats, name, answer="TEST_DIP" if test else None)
        self.given.append((self.day, name))
        self.tell("dipped", list(goats), name, "as a test" if test else "")
        await self.check(forms=True)

    async def work(self, *, wild: bool) -> None:
        for task in await self.w.tasks(*SKIN_KEYS, RETREAT):
            duty = await self.still_open(task)
            who = await self.asked_by(duty) if duty is not None else []
            if duty is not None and wild and who and self.rng.random() < 0.3:
                until = self.day + self.rng.choice([1, 3, 8]) if self.rng.random() < 0.4 else None
                await self.speak(duty, self.rng.choice(who), until)
                duty = await self.still_open(task)
                who = await self.asked_by(duty) if duty is not None else []
            if wild and self.rng.random() < 0.35:
                who = sorted(self.rng.sample(who, self.rng.randint(0, len(who))))
            if who:
                await self.dip(who)
            if await self.still_open(task) is not None:
                await self.w.done(task.id)
                await self.check()

    async def something_due(self) -> bool:
        """A duty is due, or ticks are to be counted again."""
        today = str(self.w.day)
        duties = await self.w.tasks(*SKIN_KEYS, RETREAT)
        return any(duty.due_date <= self.w.day for duty in duties) or any(
            check["result"] is None and (check["recheck_from"] or "9") <= today
            for check in await self.shed.checks()
            if not check["voided"] and today <= (check["recheck_to"] or "")
        )

    async def still_open(self, task: Task) -> Task | None:
        """The duty as it stands, when it is due and still open."""
        rows = [row for row in await self.w.tasks(*SKIN_KEYS, RETREAT) if row.id == task.id]
        return rows[0] if rows and rows[0].due_date <= self.w.day else None

    async def count_again(self) -> None:
        for check in await self.shed.checks():
            due = check["recheck_from"] is not None and check["recheck_from"] <= str(self.w.day)
            if check["result"] is not None or check["voided"] or not due:
                continue
            if str(self.w.day) > check["recheck_to"] or check["answer"] != "COUNTED":
                continue
            treated = self.number(date.fromisoformat(check["treated_on"]))
            if (
                sum(row["treated_on"] == check["treated_on"] for row in await self.shed.checks())
                > 1
            ):
                continue
            alive = 28 if self.rng.random() < self.fails else 0
            seen = await self.shed.recheck(treated, ticks=alive)
            self.tell("the dip of day", treated, seen["result"])
            await self.check()
            if seen["result"] == "FAILED" and self.rng.random() < 0.15:
                await self.shed.void_recheck(seen, worked=True)
                self.tell("counted wrong: it worked")
                await self.check()

    async def void_one(self) -> None:
        async with get_sessionmaker()() as db:
            live = select(HealthEvent.id).where(HealthEvent.voided_at.is_(None))
            events = list((await db.execute(live.order_by(HealthEvent.id))).scalars())
        if events and self.rng.random() < 0.06:
            event = self.rng.choice(events)
            await self.w.void_event(event, "Never given", scope=self.rng.choice(["event", "entry"]))
            self.tell("voided record", event)
            await self.check()


@pytest.mark.parametrize("seed", [12, 14, 20])
async def test_the_shed_is_asked_one_dip_of_the_right_goats(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    """RB7-40: random crews of one shed."""
    rng = random.Random(seed)
    w = await World.start(client, monkeypatch)
    first, goats = await w.buy(rng.randint(4, 5), "F", 30)
    await w.seller_says(goats[0], 140)
    await w.arrival([goat_row(goats[0], findings=["TICKS"]), *(goat_row(g) for g in goats[1:])])
    crew = Crew(w, rng, rng.choice([0.5, 0.8]), Shed(w))
    joins, born = rng.choice([3, 8, 17]), rng.randint(9, 13)
    for day in range(1, LAST_DAY + 1):
        w.at(day)
        wild = day < WILD_UNTIL
        if not wild and not await crew.something_due():
            continue
        await w.sweep(day)
        await crew.check(forms=day % 5 == 1)
        if day == joins:
            _second, more = await w.buy(2, "F", 18)
            await w.arrival([goat_row(goat) for goat in more])
            w.batch = first
            crew.tell("a clean load", more)
            await crew.check()
        if day == born:
            crew.tell("born", await w.kids(goats[0], "F", "M"))
            await crew.check()
        if not wild or rng.random() < 0.7:
            await crew.work(wild=wild)
        crew.fails = crew.fails if day < LAST_DAY - 24 else 0
        await crew.count_again()
        if wild:
            await crew.take_back()
            await crew.void_one()
    assert await w.asked(*SKIN_KEYS, RETREAT) == [], "\n".join(crew.story)
