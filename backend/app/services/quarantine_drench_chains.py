"""The conditional drenches of a quarantine batch, derived from the live
evidence (quarantine-v2 round B, repairs 1, 5 and 6; R4, R8 (2) and (3), R10,
R16 (2), R18 (2), Q18, CAL-BAKRID).

* ``settle_pooled_ask``: the day-1 pooled dung sample missed ('no sample
  today'), spoiled or voided is asked again, once: the next day (a voided one
  at once), while a pool taken before the batch's first drench still counts.
* ``settle_fluke``: the batch's fluke drench (triclabendazole) while a cause
  stands: a live pooled baseline taken before the batch's first drench (that
  very morning included, when the form said so) that found Fasciola eggs, or a
  missed baseline (``missed_baseline``: the drench is given to be safe; IR20).
  A pooled result has its fluke count only when its sedimentation counted the
  Fasciola eggs, 0 included (R4). Due max(day 18, the cause's result day),
  never on the batch's re-drench day.
* ``settle_redrench``: the arrival group's re-drench while it is not done: its
  causes are the group's failing counts (services/quarantine_counts); due
  max(day 25, the cause's result day, the first day a goat still owed it is 21
  days past her last closantel or oxyclozanide: IR43), never on the fluke
  drench day.
* Either of them typed on the goats' own pages (repair 6, R8 (2) and (3)): once
  the batch's duty would list nobody and some goat had the drench so, it closes
  by itself on the day of the last of those doses (``_close_given``), or is
  never booked, and stands as given for the catch-ups.
* ``settle_drench_catch_ups``: once one of these was done, each goat still owed
  it: she was not drinking that day, her dose was voided since, she was kept
  off it (her closantel under 21 days old), or (a re-drench) her own later
  failing count was followed by none. One duty per drench and day names all its
  goats; it is due from the day after the day she did not drink or the void,
  and never on the other conditional drench's day. Nothing is owed once no live
  cause is left.
* ``settle_oxyclozanide``: the re-drench and its catch-ups name oxyclozanide in
  place of closantel exactly while a live pre-drench pooled result found
  amphistome eggs (R18 (2); an owner decision in docs/clinical-signoff.md).

**Served.** A goat had the drench when a dose of hers on or after its trigger
gives it: the crew's own record of the batch's duty, whatever it held, or the
full combination on her own page (for a re-drench, the failing sample's own day
counts too). The day it was typed for decides nothing, so a date put right asks
nothing again.

**What a person decided** (IR34). A skip answers the facts the duty named (a
sample and what was found), never a row: the same result entered again under
another laboratory number asks nothing, another outcome does.

No drench is booked while no bought goat of the batch is in the shed.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Animal,
    AnimalTestResult,
    AnimalTestSample,
    Farm,
    PurchaseBatch,
    Task,
    TaskCategory,
    TaskStatus,
    quarantine_step_due,
    quarantine_step_spec,
)
from ..models.helpers import QUARANTINE_DRENCH_DAY
from ..models.medicine_reference import classes_of
from ..models.quarantine_results import FEC_POOLED, SAMPLE_FAILED, TEST_FEC
from ..utils import business_date, utcnow
from ._common import _add_protocol_task
from .quarantine_counts import CountStory, story_for_batch
from .quarantine_steps import (
    GIVEN_SINCE_CLOSURE,
    GIVEN_SINCE_NOTE,
    _DrenchDose,
    bakrid_males,
    batch_duty_list,
    count_moving,
    drench_age_from,
    farm_drench_doses,
    full_combination,
    protocol_drench,
    quarantine_dob,
    quarantine_goats,
    retitle_step,
    salicylanilide_clear_from,
    set_task_sources,
    step_untouched,
    system_skip,
    task_sources,
)
from .quarantine_treatments import VoidedDose, voided_doses

Kind = Literal["fluke", "redrench"]
FLUKE_DRENCH_KEY = "quarantine_fluke_drench"
REDRENCH_KEY = "quarantine_redrench"
DRENCH_CATCH_UP_KEY = "quarantine_drench_catch_up"
FLUKE_DRENCH_DAY = 18
REDRENCH_DAY = 25
DUNG_SAMPLE_KEY = "quarantine_dung_sample"
RESAMPLE_KEY = "quarantine_resample"
# The steps a chain reads and writes, whatever their status.
CHAIN_KEYS: frozenset[str] = frozenset(
    {FLUKE_DRENCH_KEY, REDRENCH_KEY, DRENCH_CATCH_UP_KEY, DUNG_SAMPLE_KEY, RESAMPLE_KEY}
)
_GROUP_KEY: Mapping[Kind, str] = {"fluke": FLUKE_DRENCH_KEY, "redrench": REDRENCH_KEY}
_GROUP_DAY: Mapping[Kind, int] = {"fluke": FLUKE_DRENCH_DAY, "redrench": REDRENCH_DAY}
_FLUKE_DRUG = "triclabendazole"
# Repair 4 (R4, R16 (2)): the days from the batch's first drench to its fluke
# drench (day 4 to day 18). Until then a pooled sample taken before that
# drench may still be entered; from then on the unanswered ask is a missed
# baseline, and a pooled re-sample still open can never be met.
BASELINE_DECIDED_AFTER_DAYS = FLUKE_DRENCH_DAY - QUARANTINE_DRENCH_DAY
# The steps' causes were voided (quarantine_steps SOURCE_VOIDED_SKIP_REASON).
NO_CAUSE_SKIP_REASON = "The record or result that asked for it was corrected"
POOL_TOO_LATE_SKIP_REASON = (
    "The batch was drenched before this pooled sample was taken: the fluke drench is given to be "
    "safe instead"
)
_LIVE = (TaskStatus.PENDING.value, TaskStatus.DONE.value, TaskStatus.VERIFIED.value)
_DONE = (TaskStatus.DONE.value, TaskStatus.VERIFIED.value)
_ONE_DAY = timedelta(days=1)


def baseline_missed_source(batch_id: int) -> str:
    return f"baseline-missed:{batch_id}"


def baseline_decided_on(first_drench: date) -> date:
    """The day an unanswered pooled baseline counts as missed: the fluke
    drench's own day after the batch's first drench (day 18 after day 4)."""
    return first_drench + timedelta(days=BASELINE_DECIDED_AFTER_DAYS)


def fluke_counted(result: AnimalTestResult) -> bool:
    """R4, R16 (2) (repair 3): the pooled result counted the liver fluke eggs:
    a readable count whose sedimentation gave the Fasciola eggs per gram (0
    when none were seen). A spoiled sample, a count with no sedimentation, or
    a sedimentation with the Fasciola eggs left blank, never stands for 'no
    fluke eggs'."""
    return (
        result.result != SAMPLE_FAILED
        and bool(result.sedimentation_done)
        and result.fasciola_epg is not None
    )


def before_the_drench(sample: AnimalTestSample, first: date | None) -> bool:
    """R4 'before any drench': a pool taken on an earlier day than the batch's
    first drench, or that morning when the form said it was before it (repair
    5: asked, never guessed)."""
    return (
        first is None
        or sample.sampled_on < first
        or (sample.sampled_on == first and bool(sample.before_drench))
    )


# ---------------------------------------------------------------------------
# What the chains read
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Cause:
    """One live reason of a conditional drench: the id its duty names, the fact
    it stands for, the first day a dose treats it, and the day it was known."""

    id: str
    fact: str
    trigger: date
    known_on: date


@dataclass
class _Chain:
    """One batch's evidence, read once per settle."""

    batch: PurchaseBatch
    day: date
    timezone_name: str
    goats: list[Animal]
    doses: Mapping[int, Sequence[_DrenchDose]]
    first: date | None
    pooled: Sequence[tuple[AnimalTestSample, AnimalTestResult | None]]
    story: CountStory
    steps: dict[str, list[Task]]
    voided: Mapping[int, Sequence[VoidedDose]]
    facts: Mapping[str, str]
    changed: list[int] = field(default_factory=list)
    # The drenches the batch had on its goats' own pages while its duty was not
    # even booked: the day of the last of them (repair 6).
    elsewhere: dict[Kind, date] = field(default_factory=dict)

    @property
    def baseline(self) -> list[tuple[AnimalTestSample, AnimalTestResult]]:
        """IR20: the live pooled results that decide the fluke and amphistome
        rules."""
        return [
            (sample, result)
            for sample, result in self.pooled
            if result is not None
            and sample.voided_at is None
            and sample.no_sample_reason is None
            and before_the_drench(sample, self.first)
        ]

    @property
    def amphistomes(self) -> bool:
        return any((result.amphistome_epg or 0) > 0 for _sample, result in self.baseline)

    def missed_baseline(self) -> date | None:
        """The day the batch's pooled baseline was missed (its first drench
        day), or None. It is missed once the batch is drenched and no live
        pooled sample from before that drench awaits its result or has its fluke
        count (``fluke_counted``), when

        * the pooled ask was answered (a sample, a 'no sample today' row, a
          voided one), whatever re-sample is still asked for (repair 4: that ask
          can no longer be met, so it never holds the drench back); or
        * nobody answered it by the fluke drench's own day
          (``baseline_decided_on``) and the day-1 step still asks it: until then
          a pool taken in time may be entered late. A person's Done of that step
          with no pooled row keeps round B's accepted bare Done (round C makes
          the step form-only).

        A pre-drench count entered later withdraws the drench again (derived)."""
        first = self.first
        if first is None:
            return None
        for sample, result in self.pooled:
            if sample.voided_at is not None or sample.no_sample_reason is not None:
                continue
            if before_the_drench(sample, first) and (result is None or fluke_counted(result)):
                return None
        if self.pooled:
            return first
        if self.day < baseline_decided_on(first):
            return None
        asked = any(
            task.status == TaskStatus.PENDING.value for task in self.steps.get(DUNG_SAMPLE_KEY, [])
        )
        return first if asked else None

    def causes(self, kind: Kind) -> list[Cause]:
        """The live causes of the batch's drench, in the order they arose."""
        if kind == "fluke":
            eggs = [
                Cause(
                    f"result:{result.id}",
                    _fluke_fact(sample.id),
                    sample.sampled_on + _ONE_DAY,
                    result.resulted_on,
                )
                for sample, result in self.baseline
                if (result.fasciola_epg or 0) > 0
            ]
            if eggs:
                return eggs
            missed = self.missed_baseline()
            if missed is None:
                return []
            source = baseline_missed_source(self.batch.id)
            return [Cause(source, source, self.batch.date + _ONE_DAY, missed)]
        found = [
            (sample.on, sample.result_id, sample)
            for animal_id in self.story.goats
            for sample in self.story.failing_counts(animal_id)
            if sample.result_id is not None and sample.resulted_on is not None
        ]
        return [
            Cause(
                f"result:{result_id}",
                _fact(sample.sample_id, sample.result or ""),
                on + _ONE_DAY,
                sample.resulted_on or on,
            )
            for on, result_id, sample in sorted(found, key=lambda item: (item[0], item[1]))
        ]

    def facts_of(self, task: Task) -> frozenset[str]:
        """The facts a duty named (voided results included)."""
        return frozenset(self.facts.get(cause, cause) for cause in task_sources(task))

    def group(self, kind: Kind) -> list[Task]:
        return self.steps.get(_GROUP_KEY[kind], [])

    def catch_ups(self, kind: Kind) -> list[Task]:
        return [
            task
            for task in self.steps.get(DRENCH_CATCH_UP_KEY, [])
            if (task.title_args or {}).get(kind)
        ]

    def answered(self, kind: Kind, tasks: Sequence[Task]) -> set[str]:
        """What a person's skip of these duties answered: the facts they named
        and, of a re-drench, every failing count sampled by the day of the skip,
        read since or not. A system skip decides nothing."""
        by_hand = [
            task
            for task in tasks
            if task.status == TaskStatus.SKIPPED.value and task.skipped_by_id is not None
        ]
        found = {fact for task in by_hand for fact in self.facts_of(task)}
        if kind == "redrench" and by_hand:
            last = max(
                max(_farm_day(task.skipped_at, self.timezone_name), task.due_date)
                if task.skipped_at is not None
                else task.due_date
                for task in by_hand
            )
            found |= {cause.fact for cause in self.causes(kind) if cause.trigger - _ONE_DAY <= last}
        return found


def _fact(sample_id: int, outcome: str) -> str:
    return f"res:{sample_id}:{TEST_FEC}:{outcome}"


def _fluke_fact(sample_id: int) -> str:
    """Fluke eggs in that pooled sample, whatever its worm count says."""
    return f"res:{sample_id}:{TEST_FEC}:FLUKE"


async def load_chain(db: AsyncSession, batch: PurchaseBatch, day: date) -> _Chain:
    """In a fixed number of statements."""
    farm = await db.get(Farm, batch.farm_id)
    timezone_name = farm.timezone if farm is not None else "Asia/Kolkata"
    goats = await quarantine_goats(db, batch.farm_id, batch.id)
    everyone = [
        int(animal_id)
        for animal_id in (
            await db.execute(
                select(Animal.id).where(
                    Animal.farm_id == batch.farm_id, Animal.purchase_batch_id == batch.id
                )
            )
        ).scalars()
    ]
    doses = await farm_drench_doses(
        db, batch.farm_id, everyone, since=batch.date + _ONE_DAY, upto=date.max - _ONE_DAY
    )
    days = [dose.day for own in doses.values() for dose in own]
    steps: dict[str, list[Task]] = defaultdict(list)
    for task in (
        await db.execute(
            select(Task)
            .where(
                Task.farm_id == batch.farm_id,
                Task.purchase_batch_id == batch.id,
                Task.title_key.in_(sorted(CHAIN_KEYS)),
            )
            .order_by(Task.id)
            .with_for_update()
        )
    ).scalars():
        steps[task.title_key or ""].append(task)
    pooled = [
        (sample, result)
        for sample, result in (
            await db.execute(
                select(AnimalTestSample, AnimalTestResult)
                .outerjoin(
                    AnimalTestResult,
                    and_(
                        AnimalTestResult.farm_id == AnimalTestSample.farm_id,
                        AnimalTestResult.sample_id == AnimalTestSample.id,
                        AnimalTestResult.test == TEST_FEC,
                        AnimalTestResult.voided_at.is_(None),
                    ),
                )
                .where(
                    AnimalTestSample.farm_id == batch.farm_id,
                    AnimalTestSample.purchase_batch_id == batch.id,
                    AnimalTestSample.animal_id.is_(None),
                    AnimalTestSample.kind == FEC_POOLED,
                )
                .order_by(AnimalTestSample.sampled_on, AnimalTestSample.id)
            )
        ).all()
    ]
    story, _goats, _group = await story_for_batch(db, batch)
    named = {
        int(cause.partition(":")[2])
        for key in (FLUKE_DRENCH_KEY, REDRENCH_KEY, DRENCH_CATCH_UP_KEY)
        for task in steps.get(key, [])
        for cause in task_sources(task)
        if cause.startswith("result:") and cause.partition(":")[2].isdigit()
    }
    facts = {
        f"result:{result_id}": (
            _fluke_fact(int(sample_id))
            if kind == FEC_POOLED
            else _fact(int(sample_id), str(outcome))
        )
        for result_id, sample_id, outcome, kind in (
            await db.execute(
                select(
                    AnimalTestResult.id,
                    AnimalTestResult.sample_id,
                    AnimalTestResult.result,
                    AnimalTestSample.kind,
                )
                .join(
                    AnimalTestSample,
                    and_(
                        AnimalTestSample.farm_id == AnimalTestResult.farm_id,
                        AnimalTestSample.id == AnimalTestResult.sample_id,
                    ),
                )
                .where(
                    AnimalTestResult.farm_id == batch.farm_id,
                    AnimalTestResult.id.in_(sorted(named) or [0]),
                )
            )
        ).all()
    }
    return _Chain(
        batch,
        day,
        timezone_name,
        goats,
        doses,
        min(days) if days else None,
        pooled,
        story,
        steps,
        {
            goat_id: [dose for dose in doses if dose.is_drench and dose.day > batch.date]
            for goat_id, doses in (
                await voided_doses(db, batch.farm_id, [goat.id for goat in goats])
            ).items()
        },
        facts,
    )


def _farm_day(at: datetime, timezone_name: str) -> date:
    return business_date(at, timezone_name)


def _iso(value: object) -> date | None:
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _ids(value: object) -> list[int]:
    raw = value if isinstance(value, list) else []
    return [item for item in raw if isinstance(item, int) and not isinstance(item, bool)]


# ---------------------------------------------------------------------------
# The batch's own duty
# ---------------------------------------------------------------------------
async def close_dead_pooled_asks(db: AsyncSession, chain: _Chain) -> None:
    """Repair 4: from the fluke drench's own day on, a pooled re-sample still
    open can never be met (the batch was drenched first), so the system skips
    it untouched: it neither stays on the board nor holds the release. Until
    then a re-sample taken before the drench may still be entered on it. The
    day-1 step itself is never system-closed."""
    if chain.first is None or chain.day < baseline_decided_on(chain.first):
        return
    for task in chain.steps.get(RESAMPLE_KEY, []):
        if (
            task.status == TaskStatus.PENDING.value
            and (task.title_args or {}).get("kind") == FEC_POOLED
            and await step_untouched(db, task)
        ):
            system_skip(task, POOL_TOO_LATE_SKIP_REASON)
            chain.changed.append(task.id)


@dataclass(frozen=True)
class _PoolAgain:
    """The pooled baseline is asked again: why, from which day, of whom."""

    source: str
    due: date
    goats: tuple[int, ...]


def _pool_again(chain: _Chain) -> _PoolAgain | None:
    """The last pooled row left the day-1 ask unanswered, and nothing live
    answers it (a sample at the laboratory does)."""
    if not chain.pooled:
        return None
    for sample, result in chain.pooled:
        if sample.voided_at is not None or sample.no_sample_reason is not None:
            continue
        if result is None or result.result != SAMPLE_FAILED:
            return None
    sample, result = max(
        chain.pooled, key=lambda row: (row[0].voided_at is None, row[0].sampled_on, row[0].id)
    )
    if result is not None and sample.voided_at is None:
        members = tuple(int(item) for item in sample.pool_animal_ids or [])
        return _PoolAgain(f"result:{result.id}", result.resulted_on + _ONE_DAY, members)
    if sample.voided_at is not None:
        asks_itself = any(
            task.id == sample.task_id and task.status == TaskStatus.PENDING.value
            for key in (DUNG_SAMPLE_KEY, RESAMPLE_KEY)
            for task in chain.steps.get(key, [])
        )
        return None if asks_itself else _PoolAgain(f"sample:{sample.id}", sample.sampled_on, ())
    return _PoolAgain(f"sample:{sample.id}", sample.sampled_on + _ONE_DAY, ())


async def settle_pooled_ask(db: AsyncSession, chain: _Chain) -> None:
    """The pooled baseline's own 'sample again' (IR27; see the module
    docstring): one open ask, untouched ones only are moved or closed."""
    asked = [
        task
        for task in chain.steps.get(RESAMPLE_KEY, [])
        if (task.title_args or {}).get("kind") == FEC_POOLED
    ]
    pending = [task for task in asked if task.status == TaskStatus.PENDING.value]
    again = _pool_again(chain)
    if again is None:
        for task in pending:
            if _derived(task) and await step_untouched(db, task):
                system_skip(task, NO_CAUSE_SKIP_REASON)
                chain.changed.append(task.id)
        return
    if pending:
        if await step_untouched(db, pending[0]) and _say(pending[0], [again.source]):
            chain.changed.append(pending[0].id)
        return
    decided = {
        cause
        for task in asked
        if task.status == TaskStatus.SKIPPED.value
        for cause in task_sources(task)
    }
    due = max(again.due, chain.day)
    if again.source in decided or (chain.first is not None and due >= chain.first):
        # A person skipped it, or the batch was drenched first: the drench 'to
        # be safe' stands in for it (``missed_baseline``).
        return
    wanted = [goat for goat in chain.goats if goat.id in again.goats] or chain.goats
    spec = quarantine_step_spec(
        chain.batch,
        RESAMPLE_KEY,
        due,
        animals=[(goat.id, goat.tag_number) for goat in wanted],
        extra={
            "source": again.source,
            "sources": [again.source],
            "kind": FEC_POOLED,
            "tests": [TEST_FEC],
        },
    )
    made = await _add_protocol_task(db, chain.batch, spec)
    await db.flush()
    chain.steps.setdefault(RESAMPLE_KEY, []).append(made)
    chain.changed.append(made.id)


def _off_day(batch: PurchaseBatch, due: date, taken: Collection[date]) -> date:
    """``due``, or the next handling day neither drench is due on."""
    from .test_results import handling_days

    if due not in taken:
        return due
    return next(
        (day for day in handling_days(batch) if day > due and day not in taken), due + _ONE_DAY
    )


def _derived(task: Task) -> bool:
    """A conditional drench this module keeps: one that names its causes
    (``sources``). A step made without any (a hand-made or older step) is
    never re-judged here."""
    return "sources" in (task.title_args or {}) or "source" in (task.title_args or {})


def _say(task: Task, sources: Sequence[str], **args: object) -> bool:
    """Write a duty's causes and flags; True when anything changed."""
    changed = False
    if task_sources(task) != list(sources):
        set_task_sources(task, sources)
        changed = True
    for name, value in args.items():
        said = task.title_args or {}
        if value is None or value is False:
            if name in said:
                task.title_args = {key: item for key, item in said.items() if key != name}
                changed = True
        elif said.get(name) != value:
            task.title_args = {**said, name: value}
            changed = True
    return changed


def _other(kind: Kind) -> Kind:
    return "redrench" if kind == "fluke" else "fluke"


def _known_day(chain: _Chain, kind: Kind, causes: Sequence[Cause]) -> date:
    """The drench's own day, or the day its first cause was known when later."""
    return max(
        quarantine_step_due(chain.batch, _GROUP_DAY[kind]), min(cause.known_on for cause in causes)
    )


def _first_drench(chain: _Chain, goat_id: int) -> date | None:
    """The day of her quarantine drench (her first four drugs)."""
    own = chain.doses.get(goat_id, ())
    return next((dose.day for dose in own if protocol_drench(dose, chain.batch.id)), None)


def _first_day(chain: _Chain, kind: Kind, causes: Sequence[Cause]) -> date:
    """The first day the evidence asks the batch's drench. A re-drench waits for
    the first goat that is still owed it (one re-drenched on her own page is
    not) to be clear of her last closantel."""
    due = _known_day(chain, kind, causes)
    if kind == "redrench":
        trigger = min(cause.trigger for cause in causes)
        clear = [
            salicylanilide_clear_from(chain.doses[goat.id])
            for goat in chain.goats
            if (first := _first_drench(chain, goat.id)) is not None
            and not _served(chain, kind, goat.id, trigger, first)
        ]
        due = max([due, *([min(clear)] if clear else [])])
    taken = {task.due_date for task in chain.group(_other(kind)) if task.status in _LIVE}
    return _off_day(chain.batch, due, taken)


async def _given_elsewhere(
    db: AsyncSession,
    chain: _Chain,
    kind: Kind,
    causes: Sequence[Cause],
    flags: Mapping[str, object],
) -> date | None:
    """R8 (2) and (3): the last day the batch had this drench on its goats' own
    pages, once its duty would list nobody (judged by the step's own list rule on
    the first day it could be given). None while it lists a goat, or none had
    it. A goat only her closantel keeps off it gets her own (``_owed``)."""
    on = max(chain.day, _known_day(chain, kind, causes))
    # The step as it would be asked, never stored: whom would it list?
    asked = Task(
        farm_id=chain.batch.farm_id,
        title_key=_GROUP_KEY[kind],
        title="",
        category=TaskCategory.DEWORMING.value,
        due_date=on,
        title_args={**flags, "oxyclozanide": kind == "redrench" and chain.amphistomes},
    )
    duty = await batch_duty_list(db, asked, chain.goats, on, batch=chain.batch)
    given = [
        left.date
        for left in duty.not_listed.values()
        if left.reason == "FULL_COMBINATION" and left.date is not None
    ]
    return max(given) if given and not duty.listed else None


def _close_given(task: Task, given_on: date) -> None:
    """Every goat it could list had this drench on her own page: the duty is
    done, by nobody, on the day of the last of those doses (repair 6: it neither
    asks the four drugs again nor holds the release)."""
    task.status = TaskStatus.DONE.value
    task.completed_at = utcnow()
    task.completed_by_id = None
    task.title_args = {
        **(task.title_args or {}),
        "recorded_on": given_on.isoformat(),
        "system_note": GIVEN_SINCE_NOTE,
        "closure": GIVEN_SINCE_CLOSURE,
    }


async def _settle_group(db: AsyncSession, chain: _Chain, kind: Kind) -> None:
    """The batch's one duty of this drench, while it is not done."""
    steps = chain.group(kind)
    if any(task.status in _DONE for task in steps):
        return
    answered = chain.answered(kind, steps)
    causes = [cause for cause in chain.causes(kind) if cause.fact not in answered]
    pending = [task for task in steps if task.status == TaskStatus.PENDING.value]
    if not causes:
        for task in pending:
            if _derived(task) and await step_untouched(db, task):
                _say(task, [])
                system_skip(task, NO_CAUSE_SKIP_REASON)
                chain.changed.append(task.id)
        return
    sources = [cause.id for cause in causes]
    trigger = min(cause.trigger for cause in causes).isoformat()
    missed = kind == "fluke" and sources == [baseline_missed_source(chain.batch.id)]
    flags: dict[str, object] = {"trigger_on": trigger}
    if kind == "fluke":
        flags["baseline_missed"] = missed
    given_on = await _given_elsewhere(db, chain, kind, causes, flags)
    if given_on is not None and not pending:
        chain.elsewhere[kind] = given_on
        return
    due = _first_day(chain, kind, causes)
    if pending:
        task = pending[0]
        changed = _say(task, sources, **flags)
        if given_on is not None and _derived(task) and await step_untouched(db, task):
            _close_given(task, given_on)
            chain.changed.append(task.id)
            return
        if _derived(task) and await step_untouched(db, task):
            day = max(due, min(task.due_date, max(due, chain.day)))
            if day != task.due_date:
                task.due_date = day
                changed = True
        if changed:
            retitle_step(task, chain.batch)
            chain.changed.append(task.id)
        return
    extra: dict[str, object] = {"source": sources[0], "sources": sources, "trigger_on": trigger}
    if missed:
        extra["baseline_missed"] = True
    if kind == "redrench" and chain.amphistomes:
        extra["oxyclozanide"] = True
    taken = {task.due_date for task in chain.group(_other(kind)) if task.status in _LIVE}
    on = _off_day(chain.batch, max(due, chain.day), taken)
    spec = quarantine_step_spec(chain.batch, _GROUP_KEY[kind], on, extra=extra)
    made = await _add_protocol_task(db, chain.batch, spec)
    await db.flush()
    chain.steps.setdefault(_GROUP_KEY[kind], []).append(made)
    chain.changed.append(made.id)


# ---------------------------------------------------------------------------
# Each goat's own
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _Owed:
    """A goat still owed a drench the batch had: from which day, the first day a
    dose counts, the causes, and whether she is only waiting to drink."""

    due_from: date
    trigger: date
    causes: tuple[str, ...]
    not_drinking: bool


def _done_on(chain: _Chain, task: Task) -> date:
    """The day the crew gave a finished drench duty."""
    said = _iso((task.title_args or {}).get("recorded_on"))
    if said is not None:
        return said
    if task.completed_at is not None:
        return _farm_day(task.completed_at, chain.timezone_name)
    return task.due_date


def _served(chain: _Chain, kind: Kind, goat_id: int, since: date, first: date | None) -> bool:
    """She had this drench on or after ``since`` (see the module docstring)."""
    for dose in chain.doses.get(goat_id, ()):
        by_the_crew = dose.purchase_batch_id == chain.batch.id
        if kind == "fluke":
            gives = full_combination(FLUKE_DRENCH_KEY, dose) or (by_the_crew and not dose.given)
            if gives and dose.day >= since:
                return True
            continue
        if first is None or dose.day <= first or dose.day < since - _ONE_DAY:
            continue
        if full_combination(REDRENCH_KEY, dose, oxyclozanide=chain.amphistomes) or (
            by_the_crew and count_moving(dose)
        ):
            return True
    return False


def _voided_for(chain: _Chain, kind: Kind, goat_id: int, since: date) -> VoidedDose | None:
    """Her last voided dose of this drench."""
    found = [
        item
        for item in chain.voided.get(goat_id, ())
        if item.day >= since - _ONE_DAY
        and (
            (
                _FLUKE_DRUG in item.substances
                or (item.batch_id == chain.batch.id and not item.substances)
            )
            if kind == "fluke"
            else bool(classes_of(item.substances - {_FLUKE_DRUG})) or not item.substances
        )
    ]
    return found[-1] if found else None


async def _owed(db: AsyncSession, chain: _Chain, kind: Kind) -> dict[int, _Owed]:
    """Each goat still owed this drench, once the batch had it: its own duty is
    done, or every goat it could list had it on her own page."""
    group = chain.group(kind)
    closed = [task for task in group if task.status in _DONE]
    causes = {cause.fact: cause for cause in chain.causes(kind)}
    if not causes or any(task.status == TaskStatus.PENDING.value for task in group):
        return {}
    # Each time the batch had it: the day, the first day a dose of it counts and
    # the facts it answered.
    had = [
        (
            _done_on(chain, task),
            _iso((task.title_args or {}).get("trigger_on")),
            frozenset(causes) if kind == "fluke" else chain.facts_of(task) & frozenset(causes),
        )
        for task in closed
    ]
    if kind in chain.elsewhere:
        trigger = min(cause.trigger for cause in causes.values())
        had.append((chain.elsewhere[kind], trigger, frozenset(causes)))
    if not had:
        return {}
    eggs = kind != "fluke" or baseline_missed_source(chain.batch.id) not in causes
    catch_ups = chain.catch_ups(kind)
    finished = [*closed, *(task for task in catch_ups if task.status in _DONE)]
    group_day = quarantine_step_due(chain.batch, _GROUP_DAY[kind])
    held = {
        day: (
            frozenset() if eggs else await bakrid_males(db, chain.batch.farm_id, chain.goats, day)
        )
        for day in {*(on for on, _start, _facts in had), max(chain.day, group_day)}
    }
    by_group = chain.answered(kind, group)
    found: dict[int, _Owed] = {}
    for goat in chain.goats:
        own = chain.doses.get(goat.id, ())
        first = _first_drench(chain, goat.id)
        reached = drench_age_from(quarantine_dob(goat))
        if goat.id in held[max(chain.day, group_day)]:
            continue
        reasons: list[tuple[date, frozenset[str], date]] = []  # trigger, facts, not before
        for on, counts_from, facts in had:
            if not facts or goat.id in held[on] or (reached is not None and reached > on):
                continue
            start = counts_from or on
            if kind == "redrench" and (
                first is None or first >= on or on < first + timedelta(days=14)
            ):
                # Her first four drugs came after it, or days before it: her own
                # count decides (FIRST_DRENCH_RECENT).
                continue
            reasons.append((start, facts, start))
        if kind == "redrench":
            hers = chain.story.goats.get(goat.id)
            reasons += [
                (sample.on + _ONE_DAY, frozenset({fact}), sample.resulted_on or sample.on)
                for sample in chain.story.failing_counts(goat.id)
                if hers is not None
                and not hers.follows(sample.on)
                and (fact := _fact(sample.sample_id, sample.result or "")) in causes
            ]
        mine = [
            task for task in catch_ups if goat.id in _ids((task.title_args or {}).get("animal_ids"))
        ]
        answered = by_group | chain.answered(kind, mine)
        reasons = [
            reason
            for reason in reasons
            if not reason[1] <= answered and not _served(chain, kind, goat.id, reason[0], first)
        ]
        if not reasons:
            continue
        start = max(reason[0] for reason in reasons)
        waits = [
            _done_on(chain, task)
            for task in finished
            if goat.id in _ids((task.title_args or {}).get("drench_later_ids"))
        ]
        voided = _voided_for(chain, kind, goat.id, start)
        if voided is not None and not voided.asks_again:
            # Voided with 'do not ask for it again': a person's decision.
            continue
        days = [group_day, *(reason[2] for reason in reasons), *(day + _ONE_DAY for day in waits)]
        voided_on = _farm_day(voided.voided_at, chain.timezone_name) if voided else None
        if voided_on is not None:
            days.append(voided_on + _ONE_DAY)
        if kind == "redrench":
            days.append(salicylanilide_clear_from(own))
        facts = frozenset(fact for reason in reasons for fact in reason[1])
        found[goat.id] = _Owed(
            max(days),
            start,
            tuple(causes[fact].id for fact in sorted(facts)),
            bool(waits) and (voided_on is None or max(waits) >= voided_on),
        )
    return found


async def settle_drench_catch_ups(db: AsyncSession, chain: _Chain, kind: Kind) -> None:
    """One duty per drench and day names every goat still owed it."""
    owed = await _owed(db, chain, kind)
    pending = [task for task in chain.catch_ups(kind) if task.status == TaskStatus.PENDING.value]
    if not owed and not pending:
        return
    tags = {goat.id: goat.tag_number for goat in chain.goats}
    taken: dict[int, set[date]] = defaultdict(set)
    for task in (*chain.group(_other(kind)), *chain.catch_ups(_other(kind))):
        if task.status == TaskStatus.PENDING.value or task.status in _DONE:
            # The other drench's day, given or not: the crew has tried her once.
            on = task.due_date if task.status not in _DONE else _done_on(chain, task)
            for goat_id in _ids((task.title_args or {}).get("animal_ids")) or list(tags):
                taken[goat_id].add(on)

    def on_or_after(goat_id: int, day: date) -> date:
        while day in taken[goat_id]:
            day += _ONE_DAY
        return day

    left = dict(owed)
    kept: list[Task] = []
    for task in pending:
        if _derived(task) and await step_untouched(db, task):
            kept.append(task)
            continue
        for goat_id in _ids((task.title_args or {}).get("animal_ids")):
            left.pop(goat_id, None)
    # The duty she is on already: the first that names her.
    hers = {
        goat_id: task
        for task in reversed(kept)
        for goat_id in _ids((task.title_args or {}).get("animal_ids"))
    }

    def day_of(goat_id: int) -> date:
        first = on_or_after(goat_id, left[goat_id].due_from)
        if goat_id in hers:
            return _kept_day(hers[goat_id].due_date, first, chain.day)
        return max(first, chain.day)

    for task in kept:
        days = {goat_id: day_of(goat_id) for goat_id in left}
        named = [goat_id for goat_id in days if hers.get(goat_id) is task]
        if not named:
            system_skip(task, NO_CAUSE_SKIP_REASON)
            chain.changed.append(task.id)
            continue
        on = min(days[goat_id] for goat_id in named)
        if any(days[goat_id] == task.due_date for goat_id in named):
            on = task.due_date
        # Whoever is owed it by the same day is on it (an overdue duty takes
        # everybody owed it by today); one on another duty stays there.
        stay = {
            goat_id: left.pop(goat_id)
            for goat_id, day in days.items()
            if day == on
            or (hers.get(goat_id, task) is task and max(day, chain.day) == max(on, chain.day))
        }
        if _write_catch_up(chain, task, kind, on, stay, tags):
            chain.changed.append(task.id)
    plan: dict[date, dict[int, _Owed]] = defaultdict(dict)
    for goat_id, item in left.items():
        plan[on_or_after(goat_id, max(item.due_from, chain.day))][goat_id] = item
    for on, goats in sorted(plan.items()):
        spec = quarantine_step_spec(
            chain.batch,
            DRENCH_CATCH_UP_KEY,
            on,
            animals=[(goat_id, tags[goat_id]) for goat_id in goats],
            extra=_catch_up_args(chain, kind, goats),
        )
        made = await _add_protocol_task(db, chain.batch, spec)
        await db.flush()
        chain.steps.setdefault(DRENCH_CATCH_UP_KEY, []).append(made)
        chain.changed.append(made.id)


def _kept_day(due: date, due_from: date, today_: date) -> date:
    """A duty's day by the evidence: later when it is asked later, forward when
    it was dated later than needed; time alone never moves it."""
    if due < due_from:
        return due_from
    return min(due, max(due_from, today_))


def _catch_up_args(chain: _Chain, kind: Kind, goats: Mapping[int, _Owed]) -> dict[str, object]:
    items = list(goats.values())
    sources = list(dict.fromkeys(cause for item in items for cause in item.causes))
    args: dict[str, object] = {
        kind: True,
        "trigger_on": min(item.trigger for item in items).isoformat(),
        "source": sources[0],
        "sources": sources,
    }
    if kind == "redrench" and chain.amphistomes:
        args["oxyclozanide"] = True
    if sources == [baseline_missed_source(chain.batch.id)]:
        args["baseline_missed"] = True
    waiting = sorted(goat_id for goat_id, item in goats.items() if item.not_drinking)
    if waiting:
        args["not_drinking_ids"] = waiting
    return args


def _write_catch_up(
    chain: _Chain,
    task: Task,
    kind: Kind,
    on: date,
    goats: Mapping[int, _Owed],
    tags: Mapping[int, str],
) -> bool:
    spec = quarantine_step_spec(
        chain.batch,
        DRENCH_CATCH_UP_KEY,
        on,
        animals=[(goat_id, tags[goat_id]) for goat_id in goats],
        extra=_catch_up_args(chain, kind, goats),
    )
    if (task.due_date, task.title, task.title_args) == (on, spec["title"], spec["title_args"]):
        return False
    task.due_date, task.title, task.title_args = on, spec["title"], spec["title_args"]
    return True


async def settle_oxyclozanide(db: AsyncSession, chain: _Chain) -> None:
    """The oxyclozanide flag of the batch's PENDING untouched re-drench and
    re-drench catch-ups follows its live amphistome evidence."""
    for task in (*chain.group("redrench"), *chain.catch_ups("redrench")):
        if task.status != TaskStatus.PENDING.value:
            continue
        if bool((task.title_args or {}).get("oxyclozanide")) == chain.amphistomes:
            continue
        if not await step_untouched(db, task):
            continue
        _say(task, task_sources(task), oxyclozanide=chain.amphistomes)
        retitle_step(task, chain.batch)
        chain.changed.append(task.id)


async def settle_drench_chains(
    db: AsyncSession, batch: PurchaseBatch, business_day: date
) -> list[int]:
    """Every conditional drench of the batch, from its live evidence. Returns
    the duties it booked, changed or closed."""
    chain = await load_chain(db, batch, business_day)
    if not chain.goats:
        return []
    await close_dead_pooled_asks(db, chain)
    await settle_pooled_ask(db, chain)
    await _settle_group(db, chain, "fluke")
    await _settle_group(db, chain, "redrench")
    await settle_drench_catch_ups(db, chain, "fluke")
    await settle_drench_catch_ups(db, chain, "redrench")
    await settle_oxyclozanide(db, chain)
    await db.flush()
    return list(dict.fromkeys(chain.changed))


__all__ = [
    "BASELINE_DECIDED_AFTER_DAYS",
    "CHAIN_KEYS",
    "POOL_TOO_LATE_SKIP_REASON",
    "baseline_decided_on",
    "baseline_missed_source",
    "before_the_drench",
    "fluke_counted",
    "load_chain",
    "settle_drench_chains",
]
