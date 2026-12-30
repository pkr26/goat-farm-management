"""The home herd's one brucellosis test after a confirmed positive
(quarantine-v2 round B; R40 (3); repair 5, design 3).

One duty of the farm, closed by the samples form (never a bare Done, never
skipped): the blood (RBPT) of every ACTIVE female of 6 months or more, or of
unknown age, and every breeding male that was in a herd pen when the positive
was read. Left out: confirmed positives, goats with their own open case, goats
owed their own retest because they shared the shed with the reactor, and goats
bled since 30 days before the positive's sample. A doe within 30 days of a
kidding or loss is asked by a duty of her own from day 30 (WOAH Code 8.4.10:
females at least 30 days after they gave birth).

A positive is covered once the herd was bled, through that duty, from 30 days
before the positive's own sample day on; a later one joins the open duty. The
duty is made with the positive; on a farm with no goat to bleed the next sweep
closes it with that reason, once, for every positive it names, and no sweep
makes another (repair 6). The two later rounds WOAH asks for are the follow-up
cluster 'brucellosis-herd-rounds'. The settle step books, rewrites and closes
the duty (services/quarantine_settle); the form's list is ``home_herd_goats``.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    Animal,
    AnimalStatus,
    AnimalTestResult,
    AnimalTestSample,
    BreedingRecord,
    Bucket,
    KiddingRecord,
    Task,
    TaskCategory,
    TaskStatus,
)
from ..models.quarantine_results import SERUM, TEST_RBPT
from ..utils import add_months, business_date, utcnow
from ._common import _add_task
from .bars import WardStay, ward_stays
from .brucellosis_case import CASE_CLOSED_SKIP_REASON, Episode, positives
from .quarantine_facts import HORIZON_DAYS, Facts, named_goats
from .quarantine_steps import (
    ANSWERED_CLOSURE,
    quarantine_dob,
    sampled_through,
    system_skip,
    task_sources,
)
from .quarantine_wants import Want, iso, sample_again
from .test_evidence import attempts, load_samples
from .test_results import (
    BRUCELLOSIS_HOME_HERD_TEST_KEY,
    BRUCELLOSIS_RETEST_MIN_DAYS,
    BRUCELLOSIS_TEST_MIN_AGE_MONTHS,
    BRUCELLOSIS_TESTS,
    HERD_TEST_SAMPLE_KEY,
    RBPT_KEY,
    RETEST_KEY,
    task_ask_key,
)

if TYPE_CHECKING:
    from .quarantine_settle import Settled

GAP = timedelta(days=BRUCELLOSIS_RETEST_MIN_DAYS)
HOME_HERD_TITLE = (
    "Brucellosis test of the home herd once: blood (RBPT) of every female 6 months+ and every "
    "breeding male"
)
NOBODY_LEFT_SKIP_REASON = "No goat of the home herd is left to test"
_FINISHED = (TaskStatus.DONE.value, TaskStatus.VERIFIED.value)


@dataclass(frozen=True)
class HerdPositive:
    """One confirmed positive the home herd answers for."""

    animal_id: int
    tag: str
    here: bool
    sampled_on: date
    read_on: date

    @property
    def bled_from(self) -> date:
        """The first day the herd's own blood counts for it."""
        return self.sampled_on - GAP


@dataclass
class HomeHerd:
    """What the home herd still owes on ``day``."""

    day: date
    open: list[HerdPositive] = field(default_factory=list)
    duty: Task | None = None
    owed: list[Animal] = field(default_factory=list)
    # Does asked on their own day: {doe: the day}.
    fresh: dict[int, date] = field(default_factory=dict)
    # Goats the form marked 'no sample today', or whose blood failed.
    again: list[Want] = field(default_factory=list)
    names: Mapping[int, str] = field(default_factory=dict)
    # Positives whose duty closed because no goat was left to bleed.
    nobody_for: set[int] = field(default_factory=set)

    @property
    def named(self) -> set[int]:
        found = {*self.fresh, *(want.animal_id or 0 for want in self.again)}
        return found - {0}

    def wants(self, facts: Facts) -> list[Want]:
        """The herd goats asked on a duty of their own."""
        found = [
            Want(
                RBPT_KEY,
                doe_id,
                on,
                (f"home-herd:{doe_id}",),
                {"not_before": on.isoformat()},
                why="AFTER_KIDDING",
            )
            for doe_id, on in sorted(self.fresh.items())
            if facts.active(doe_id) and not facts.in_shed(doe_id)
        ]
        return [*found, *(want for want in self.again if facts.active(want.animal_id or 0))]


def home_herd_pending(farm_id: int) -> ColumnElement[bool]:
    """SQL: the farm has an open home-herd duty."""
    return (
        select(Task.id)
        .where(
            Task.farm_id == farm_id,
            Task.title_key == BRUCELLOSIS_HOME_HERD_TEST_KEY,
            Task.status == TaskStatus.PENDING.value,
        )
        .exists()
    )


async def _positives_read(
    db: AsyncSession, farm_id: int, episodes: Mapping[int, Sequence[Episode]]
) -> list[HerdPositive]:
    """Each confirmed positive with its sample's day and the day it was read."""
    found = positives(episodes)
    result_ids = [episode.closed_by_result_id for episode in found.values()]
    rows = {
        int(result_id): (sampled_on, resulted_on)
        for result_id, sampled_on, resulted_on in (
            await db.execute(
                select(
                    AnimalTestResult.id, AnimalTestSample.sampled_on, AnimalTestResult.resulted_on
                )
                .join(
                    AnimalTestSample,
                    and_(
                        AnimalTestSample.farm_id == AnimalTestResult.farm_id,
                        AnimalTestSample.id == AnimalTestResult.sample_id,
                    ),
                )
                .where(
                    AnimalTestResult.farm_id == farm_id,
                    AnimalTestResult.id.in_([item for item in result_ids if item] or [0]),
                )
            )
        ).all()
    }
    goats = {
        int(animal_id): (str(tag), status == AnimalStatus.ACTIVE.value)
        for animal_id, tag, status in (
            await db.execute(
                select(Animal.id, Animal.tag_number, Animal.status).where(
                    Animal.farm_id == farm_id, Animal.id.in_(sorted(found) or [0])
                )
            )
        ).all()
    }
    return [
        HerdPositive(animal_id, *goats[animal_id], *rows[episode.closed_by_result_id or 0])
        for animal_id, episode in sorted(found.items())
        if (episode.closed_by_result_id or 0) in rows
    ]


async def _duties(db: AsyncSession, farm_id: int) -> tuple[Task | None, list[Task], set[int]]:
    """(the open duty, the finished ones, the positives whose duty closed with
    nobody to bleed)."""
    rows = list(
        (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == farm_id,
                    Task.title_key == BRUCELLOSIS_HOME_HERD_TEST_KEY,
                    or_(
                        Task.status.in_([TaskStatus.PENDING.value, *_FINISHED]),
                        Task.skip_reason == NOBODY_LEFT_SKIP_REASON,
                    ),
                )
                .order_by(Task.id)
            )
        ).scalars()
    )
    waiting = [task for task in rows if task.status == TaskStatus.PENDING.value]
    empty = {
        goat
        for task in rows
        if task.status == TaskStatus.SKIPPED.value
        for goat in names_a_positive(task)
    }
    finished = [task for task in rows if task.status in _FINISHED]
    return (waiting[0] if waiting else None), finished, empty


async def _bled_through(db: AsyncSession, farm_id: int, tasks: Sequence[Task]) -> dict[int, date]:
    """The last day blood was taken through each finished duty."""
    return {
        int(task_id): on
        for task_id, on in (
            await db.execute(
                select(AnimalTestSample.task_id, func.max(AnimalTestSample.sampled_on))
                .where(
                    AnimalTestSample.farm_id == farm_id,
                    AnimalTestSample.task_id.in_([task.id for task in tasks] or [0]),
                    AnimalTestSample.no_sample_reason.is_(None),
                    AnimalTestSample.voided_at.is_(None),
                )
                .group_by(AnimalTestSample.task_id)
            )
        ).all()
    }


@dataclass
class _Herd:
    """The herd pens' goats of the breeding cohort's sex, and their facts."""

    goats: list[Animal]
    stays: Mapping[int, Sequence[WardStay]]
    ended: dict[int, list[date]]
    bled: dict[int, list[date]]
    held: set[int]

    def in_the_herd_on(self, goat: Animal, on: date) -> bool:
        """She was in a herd pen that day."""
        came = goat.purchase_date or goat.date_of_birth or date.min
        return came <= on and not any(
            stay.start <= on <= (stay.end or date.max) for stay in self.stays.get(goat.id, ())
        )

    def old_enough(self, goat: Animal, on: date) -> bool:
        dob = quarantine_dob(goat)
        return dob is None or dob <= add_months(on, -BRUCELLOSIS_TEST_MIN_AGE_MONTHS)

    def fresh_until(self, goat: Animal, on: date) -> date | None:
        """The day she may be bled after a kidding or loss of the last 30 days."""
        lately = [day for day in self.ended.get(goat.id, ()) if on - GAP < day <= on]
        return max(lately) + GAP if lately else None

    def bled_since(self, goat: Animal, since: date) -> bool:
        return any(day >= since for day in self.bled.get(goat.id, ()))


async def _load_herd(db: AsyncSession, farm_id: int, since: date) -> _Herd:
    """In a fixed number of statements."""
    goats = list(
        (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == farm_id,
                    Animal.status == AnimalStatus.ACTIVE.value,
                    or_(
                        Animal.sex == "F",
                        Animal.retain_as_sire.is_(True),
                        Animal.current_bucket == Bucket.BREEDING.value,
                    ),
                )
                .order_by(Animal.id)
            )
        ).scalars()
    )
    ended: dict[int, list[date]] = defaultdict(list)
    births = select(KiddingRecord.doe_id, KiddingRecord.date).where(
        KiddingRecord.farm_id == farm_id, KiddingRecord.date >= since - GAP
    )
    losses = select(BreedingRecord.doe_id, BreedingRecord.loss_date).where(
        BreedingRecord.farm_id == farm_id, BreedingRecord.loss_date >= since - GAP
    )
    for doe_id, on in (await db.execute(births.union_all(losses))).all():
        ended[int(doe_id)].append(on)
    bled: dict[int, list[date]] = defaultdict(list)
    for animal_id, on in (
        await db.execute(
            select(AnimalTestSample.animal_id, AnimalTestSample.sampled_on).where(
                AnimalTestSample.farm_id == farm_id,
                AnimalTestSample.animal_id.is_not(None),
                AnimalTestSample.kind == SERUM,
                AnimalTestSample.sampled_on >= since,
                AnimalTestSample.no_sample_reason.is_(None),
                AnimalTestSample.voided_at.is_(None),
                or_(
                    *(
                        AnimalTestSample.tests_requested.contains([test])
                        for test in sorted(BRUCELLOSIS_TESTS)
                    )
                ),
            )
        )
    ).all():
        bled[int(animal_id)].append(on)
    return _Herd(goats, await ward_stays(db, farm_id, goats), ended, bled, set())


async def _own_ask_or_case(db: AsyncSession, farm_id: int) -> set[int]:
    """The goats asked on their own: a confirmed positive, an open case, or a
    retest duty that names her (she shared the shed with the reactor)."""
    from ..models import BrucellosisInvestigation
    from ..models.quarantine_results import INVESTIGATION_OPEN
    from .brucellosis_case import CLOSED_POSITIVE

    held = {
        int(animal_id)
        for animal_id in (
            await db.execute(
                select(BrucellosisInvestigation.animal_id).where(
                    BrucellosisInvestigation.farm_id == farm_id,
                    BrucellosisInvestigation.voided_at.is_(None),
                    BrucellosisInvestigation.status.in_([INVESTIGATION_OPEN, CLOSED_POSITIVE]),
                )
            )
        ).scalars()
    }
    for task in (
        await db.execute(
            select(Task).where(
                Task.farm_id == farm_id,
                Task.status == TaskStatus.PENDING.value,
                Task.title_key.in_([RETEST_KEY, HERD_TEST_SAMPLE_KEY]),
            )
        )
    ).scalars():
        if task_ask_key(task) == RETEST_KEY:
            held |= set(named_goats(task))
    return held


def _listed(
    herd: _Herd, on: date, *, read_on: date, since: date, held: Collection[int]
) -> tuple[list[Animal], dict[int, date]]:
    """(the goats the home-herd form lists on ``on``, the does asked on their
    own day after a kidding or loss)."""
    listed: list[Animal] = []
    fresh: dict[int, date] = {}
    for goat in herd.goats:
        if (
            goat.id in held
            or goat.current_bucket == Bucket.QUARANTINE.value
            or not herd.in_the_herd_on(goat, read_on)
            or not herd.old_enough(goat, on)
            or herd.bled_since(goat, since)
        ):
            continue
        until = herd.fresh_until(goat, on)
        if until is not None and until > on:
            fresh[goat.id] = until
        else:
            listed.append(goat)
    return listed, fresh


async def load_home_herd(
    db: AsyncSession,
    farm_id: int,
    episodes: Mapping[int, Sequence[Episode]],
    day: date,
    timezone_name: str,
) -> HomeHerd:
    """What the home herd owes for the farm's confirmed positives (nothing is
    read of the herd while there is none)."""
    state = HomeHerd(day)
    state.duty, finished, state.nobody_for = await _duties(db, farm_id)
    waiting = names_a_positive(state.duty) if state.duty is not None else []
    # The herd's test of a goat that left is not judged again once the duties
    # of that year are deleted (services/retention), unless it is still open.
    horizon = day - timedelta(days=HORIZON_DAYS)
    found = [
        item
        for item in await _positives_read(db, farm_id, episodes)
        if item.here or item.read_on >= horizon or item.animal_id in waiting
    ]
    if not found:
        return state
    bled = await _bled_through(db, farm_id, finished)
    rounds = [
        bled.get(task.id)
        or (business_date(task.completed_at, timezone_name) if task.completed_at else task.due_date)
        for task in finished
    ]
    state.open = [item for item in found if not any(day_ >= item.bled_from for day_ in rounds)]
    herd = await _load_herd(db, farm_id, min(item.bled_from for item in found))
    held = await _own_ask_or_case(db, farm_id)
    if state.open:
        since = max(item.bled_from for item in state.open)
        read_on = max(item.read_on for item in state.open)
        judged = day if state.duty is not None else read_on
        listed, fresh = _listed(herd, day, read_on=read_on, since=since, held=held)
        if state.duty is None:
            # A doeling that turns 6 months later joins a round that is on; she
            # opens none of her own.
            listed = [goat for goat in listed if herd.old_enough(goat, judged)]
        state.owed, state.fresh = listed, fresh
    for item in found:
        # A doe that had just kidded when the herd was bled still has her day.
        over = [day_ for day_ in rounds if day_ >= item.bled_from]
        if not over:
            continue
        _at, late = _listed(herd, max(over), read_on=item.read_on, since=item.bled_from, held=held)
        state.fresh |= {doe: until for doe, until in late.items() if doe not in state.fresh}
    state.names = {goat.id: goat.tag_number for goat in herd.goats}
    state.again = await _missed(db, farm_id, [*finished, *([state.duty] if state.duty else [])])
    return state


async def _missed(db: AsyncSession, farm_id: int, tasks: Sequence[Task]) -> list[Want]:
    """The herd goats whose blood was not taken, or could not be read: each is
    asked again on a duty of her own (IR27)."""
    asked = {
        int(animal_id): on
        for animal_id, on in (
            await db.execute(
                select(AnimalTestSample.animal_id, func.min(AnimalTestSample.sampled_on))
                .where(
                    AnimalTestSample.farm_id == farm_id,
                    AnimalTestSample.task_id.in_([task.id for task in tasks] or [0]),
                    AnimalTestSample.animal_id.is_not(None),
                )
                .group_by(AnimalTestSample.animal_id)
            )
        ).all()
    }
    if not asked:
        return []
    samples, _said = await load_samples(db, farm_id, sorted(asked), ())
    found: list[Want] = []
    for animal_id, since in sorted(asked.items()):
        tried = attempts(samples.get(animal_id, ()), SERUM, (TEST_RBPT,), since)
        if tried.state == "AGAIN":
            found.append(sample_again(SERUM, TEST_RBPT, animal_id, tried, f"home-herd:{animal_id}"))
    return found


async def home_herd_goats(db: AsyncSession, task: Task, day: date) -> list[Animal]:
    """The goats the duty's samples form lists for blood taken on ``day``."""
    args = task.title_args or {}
    read_on, since = iso(args.get("read_on")), iso(args.get("bled_from"))
    if read_on is None or since is None:
        return []
    herd = await _load_herd(db, task.farm_id, since)
    held = await _own_ask_or_case(db, task.farm_id)
    listed, _fresh = _listed(herd, day, read_on=read_on, since=since, held=held)
    return listed


async def settle_home_herd(
    db: AsyncSession,
    state: HomeHerd,
    facts: Facts,
    wants: Sequence[Want],
    out: Settled,
    *,
    sweep: bool,
) -> None:
    """At most one open duty of the farm. The one made for a positive on a farm
    with no goat to bleed is closed by the next sweep, and not made again
    until there is one."""
    owing = {want.animal_id for want in wants if want.key == RETEST_KEY}
    owed = [goat for goat in state.owed if goat.id not in owing]
    duty = state.duty
    if duty is not None:
        held = (
            await db.execute(
                select(Task.id).where(Task.id == duty.id).with_for_update(skip_locked=True)
            )
        ).first()
        if held is None:
            return
    if not state.open:
        if duty is not None and duty.rejected_at is None:
            await _close(db, duty, False, out)
        return
    if duty is None and not _to_make(state, owed, sweep=sweep):
        return
    causes = [f"case:{item.animal_id}" for item in state.open]
    args: dict[str, object] = {
        "tag": state.open[0].tag[:50],
        "read_on": max(item.read_on for item in state.open).isoformat(),
        "bled_from": max(item.bled_from for item in state.open).isoformat(),
        "source": causes[0],
        "sources": causes,
    }
    if duty is not None:
        # Every open positive is named, also when nobody is left to bleed: the
        # duty closes for all of them, once.
        said = {**args, "due_date": duty.due_date.isoformat()}
        if duty.title_args != said:
            duty.title_args = said
            out.changed += 1
        # A farm with no female and no breeding male left is swept no more.
        over = not owed and duty.rejected_at is None
        if over and (sweep or not state.names or await sampled_through(db, duty)):
            await _close(db, duty, True, out)
        return
    due = max(facts.day, max(item.read_on for item in state.open))
    made = await _add_task(
        db,
        facts.farm_id,
        HOME_HERD_TITLE,
        due,
        TaskCategory.HEALTH_CHECK,
        title_key=BRUCELLOSIS_HOME_HERD_TEST_KEY,
        title_args={**args, "due_date": due.isoformat()},
    )
    await db.flush()
    out.created.append(made.id)


def _to_make(state: HomeHerd, owed: Sequence[Animal], *, sweep: bool) -> bool:
    """A duty is made for goats to bleed; with none, only by the write that read
    the positive, never by the sweep that would close it (IR22)."""
    if owed:
        return True
    return not sweep and any(item.animal_id not in state.nobody_for for item in state.open)


async def _close(db: AsyncSession, duty: Task, asked: bool, out: Settled) -> None:
    """Nobody is left to bleed, or no positive asks for it any more."""
    if await sampled_through(db, duty):
        duty.status = TaskStatus.DONE.value
        duty.completed_by_id = None
        duty.completed_at = utcnow()
        duty.title_args = {**(duty.title_args or {}), "closure": ANSWERED_CLOSURE}
    else:
        system_skip(duty, NOBODY_LEFT_SKIP_REASON if asked else CASE_CLOSED_SKIP_REASON)
    out.closed.append(duty.id)


def names_a_positive(task: Task) -> list[int]:
    """The goats whose positive a home-herd duty answers for."""
    return [
        int(cause.partition(":")[2])
        for cause in task_sources(task)
        if cause.startswith("case:") and cause.partition(":")[2].isdigit()
    ]


__all__ = [
    "HerdPositive",
    "HomeHerd",
    "home_herd_goats",
    "home_herd_pending",
    "load_home_herd",
    "settle_home_herd",
]
