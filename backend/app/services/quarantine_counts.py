"""Each goat's worm-count story in quarantine (quarantine-v2 round B, repair
1: design D4; R16 (1), R18 (2), R35, OD-9).

A pure function of the arrival group's live evidence (every same-farm,
same-date batch), re-derived after every write or void:

* her count-moving drenches: live farm drenches since the day after her
  purchase (quarantine_steps.count_moving: a flukicide-only drench never
  moves a floor);
* her own live FEC samples and their live results.

For a sample day ``s``, L(s) is her latest count-moving drench dated before
``s``; the count is valid when ``s >= L(s) + 14`` (SDSU, WormBoss: 14 days
after the drench; a same-day drench never refuses that day's sample). T is
the earliest valid positive count's sample day in the group, + 1. A positive
count judges her four-drug protocol drench (quarantine_steps.protocol_drench:
recorded through her batch, or the full combination), so one of a goat that
never had it is no failing count (repair 5, IR32). Her re-drench dose R is her
first such drench dated on or after the failing sample's day, with her protocol
drench before it (a late first drench is never mistaken for a re-drench). A
count read on the farm the day it is sampled books its re-drench for that same
day (repair 4; R8 (2): the trigger is the failed count's result): a drench on a
sample's day follows the sample, as her floor already reads it
(GoatStory.follows, .redrench_on). Her
after-re-drench count is her first valid count with ``s >= R + 14``: if it
is positive she is meat only (EGGS_AFTER_REDRENCH, settled by
services/bars.settle_bars). Any other valid positive count is a failing
count (the re-drench chain's causes, services/quarantine_drench_chains).

Her owed count follows her latest count-moving drench L: a goat ACTIVE in
QUARANTINE with no valid count at ``L + 14`` or later (pending, or resulted
other than SAMPLE_FAILED), no EGGS_AFTER_REDRENCH bar and no count ask of
hers at that floor skipped by a person (IR8; repair 2: a Done, or the counts
form's own close of the day-18 step once the goats it asked that day were
answered, is no decision about a goat with no sample through it, who may not
even have been asked), and, unless her count is the one after her re-drench,
no close by a person of her batch's day-18 step, on or after L + 14, with no
row ever saved through it (round B keeps that step's bare Done: it decided the
first post-drench counts due by the day it was tapped, never a later goat's,
repair 5, nor the counts after a re-drench, R35), is owed exactly one count
ask:
REDRENCH_COUNTS when L is her re-drench dose R, else COUNT_CATCH_UP; while
her batch's day-18 step is still PENDING (and L is not R) it is that ask; the
step itself falls on the first day a goat of the batch can be counted, never
before day 18. A goat marked 'no sample today' on an ask still open for the
others is asked again the next day on one of her own (repair 5).
``settle_counts`` books it (source 'counts'), due max(L + 14, the
business day, her latest no-sample or failed day + 1), not before L + 14,
and takes her off every PENDING count ask that no longer fits (a later drench
moved her floor, she has been counted, or no drench of hers stands any more).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Animal,
    AnimalStatus,
    AnimalTestResult,
    AnimalTestSample,
    Bucket,
    Farm,
    PurchaseBatch,
    Task,
    TaskStatus,
    quarantine_step_due,
)
from ..models.helpers import (
    QUARANTINE_DUNG_COUNTS_MOVED_TITLE,
    QUARANTINE_STEP_BY_KEY,
    quarantine_protocol_day,
)
from ..models.quarantine_results import (
    FEC,
    POSITIVE,
    SAMPLE_FAILED,
    TEST_FEC,
)
from ..utils import business_date, utcnow

if TYPE_CHECKING:
    from .bars import BarFact

POST_DRENCH_COUNT_DAYS = 14
COUNT_MOVED_SKIP_REASON = "Her count moved to {date}: a later drench"
COUNTED_SKIP_REASON = "She has been counted"
NO_DRENCH_SKIP_REASON = "No drench of hers stands: she is counted 14 days after her next one"
SAMPLED_DONE_NOTE = "Every goat it lists was sampled or marked 'no sample today'"
COUNTS_SOURCE = "counts"
DUNG_COUNTS_KEY = "quarantine_dung_counts"
REDRENCH_COUNTS_KEY = "quarantine_redrench_counts"
COUNT_CATCH_UP_KEY = "quarantine_count_catch_up"
COUNT_ASK_KEYS: frozenset[str] = frozenset(
    {DUNG_COUNTS_KEY, REDRENCH_COUNTS_KEY, COUNT_CATCH_UP_KEY}
)
_GAP = timedelta(days=POST_DRENCH_COUNT_DAYS)


@dataclass(frozen=True)
class StoryDrench:
    day: date
    event_id: int
    moving: bool
    redrench_like: bool


@dataclass(frozen=True)
class StorySample:
    sample_id: int
    on: date
    task_id: int | None
    no_sample: bool
    result: str | None
    result_id: int | None
    resulted_on: date | None

    @property
    def usable(self) -> bool:
        """A real sample whose result is pending or readable."""
        return not self.no_sample and self.result != SAMPLE_FAILED


@dataclass
class GoatStory:
    """One goat's drenches and own counts (oldest first)."""

    animal_id: int
    drenches: list[StoryDrench] = field(default_factory=list)
    samples: list[StorySample] = field(default_factory=list)

    def latest_moving_before(self, on: date) -> date | None:
        days = [dose.day for dose in self.drenches if dose.moving and dose.day < on]
        return max(days) if days else None

    def floor_on(self, on: date) -> date | None:
        """The first day a count sampled on ``on`` counts (L(on) + 14)."""
        latest = self.latest_moving_before(on)
        return latest + _GAP if latest is not None else None

    def valid(self, sample: StorySample) -> bool:
        floor = self.floor_on(sample.on)
        return floor is not None and sample.on >= floor

    @property
    def latest_moving(self) -> date | None:
        days = [dose.day for dose in self.drenches if dose.moving]
        return max(days) if days else None

    def follows(self, sample_on: date) -> bool:
        """Repair 4 (R18 (2)): a re-drench of hers treats what a sample of
        ``sample_on`` found: one given on the sample's own day (it follows
        the sample, as her floor reads it) or later. While one does, she is
        never asked the four drugs again for that count."""
        return any(dose.redrench_like and dose.day >= sample_on for dose in self.drenches)

    def redrench_on(self, dose: StoryDrench, failing_on: date) -> bool:
        """Whether ``dose`` is a re-drench for the group's first failing count,
        sampled on ``failing_on``: dated on or after it, when she had her
        protocol drench (recorded through her batch, or the full combination)
        before (repair 5, IR32: her first four-drug drench, whatever single
        wormer came before it, is no re-drench)."""
        return dose.redrench_like and dose.day >= failing_on and self.protocol_before(dose.day)

    def protocol_before(self, on: date) -> bool:
        """She had the quarantine's four-drug drench before ``on``: only then
        does a count judge it, or a later one repeat it."""
        return any(dose.redrench_like and dose.day < on for dose in self.drenches)

    def valid_positives(self) -> list[StorySample]:
        return [
            sample
            for sample in self.samples
            if sample.usable
            and sample.result == POSITIVE
            and self.valid(sample)
            and self.protocol_before(sample.on)
        ]


@dataclass(frozen=True)
class CountStory:
    """The arrival group's story: each goat's, T and each goat's R."""

    goats: Mapping[int, GoatStory]
    trigger: date | None
    redrench_dose: Mapping[int, date]

    def after_redrench_count(self, animal_id: int) -> StorySample | None:
        """Her first valid usable count sampled R + 14 or later."""
        story = self.goats.get(animal_id)
        dose = self.redrench_dose.get(animal_id)
        if story is None or dose is None:
            return None
        return next(
            (
                sample
                for sample in sorted(story.samples, key=lambda item: (item.on, item.sample_id))
                if sample.usable and story.valid(sample) and sample.on >= dose + _GAP
            ),
            None,
        )

    def failing_counts(self, animal_id: int) -> list[StorySample]:
        """Her valid positive counts other than her after-re-drench count."""
        story = self.goats.get(animal_id)
        if story is None:
            return []
        after = self.after_redrench_count(animal_id)
        return [
            sample
            for sample in story.valid_positives()
            if after is None or sample.sample_id != after.sample_id
        ]

    def eggs_after_redrench(self, animal_id: int) -> StorySample | None:
        """Her after-re-drench count when it found strongyle-type eggs."""
        after = self.after_redrench_count(animal_id)
        if after is not None and after.result == POSITIVE:
            return after
        return None


def build_story(
    drenches: Mapping[int, Sequence[StoryDrench]],
    samples: Mapping[int, Sequence[StorySample]],
) -> CountStory:
    """The pure story of an arrival group (see the module docstring)."""
    goats: dict[int, GoatStory] = {}
    for animal_id in sorted({*drenches, *samples}):
        goats[animal_id] = GoatStory(
            animal_id,
            sorted(drenches.get(animal_id, ()), key=lambda dose: (dose.day, dose.event_id)),
            sorted(samples.get(animal_id, ()), key=lambda sample: (sample.on, sample.sample_id)),
        )
    positives = [sample.on for story in goats.values() for sample in story.valid_positives()]
    if not positives:
        return CountStory(goats, None, {})
    failing_on = min(positives)
    dose_of: dict[int, date] = {}
    for animal_id, story in goats.items():
        redrench = next(
            (dose.day for dose in story.drenches if story.redrench_on(dose, failing_on)), None
        )
        if redrench is not None:
            dose_of[animal_id] = redrench
    return CountStory(goats, failing_on + timedelta(days=1), dose_of)


# ---------------------------------------------------------------------------
# Loading the evidence
# ---------------------------------------------------------------------------
async def group_goats(
    db: AsyncSession, farm_id: int, batches: Sequence[PurchaseBatch]
) -> list[Animal]:
    """Every goat of the group's batches (any status), in id order."""
    if not batches:
        return []
    return list(
        (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == farm_id,
                    Animal.purchase_batch_id.in_([batch.id for batch in batches]),
                )
                .order_by(Animal.id)
            )
        ).scalars()
    )


async def load_story(
    db: AsyncSession, farm_id: int, batches: Sequence[PurchaseBatch]
) -> tuple[CountStory, list[Animal]]:
    """The arrival group's story and its goats."""
    from .quarantine_steps import count_moving, farm_drench_doses, protocol_drench

    goats = await group_goats(db, farm_id, batches)
    if not goats:
        return CountStory({}, None, {}), []
    by_batch = {batch.id: batch for batch in batches}
    drenches: dict[int, list[StoryDrench]] = {}
    earliest = min(batch.date for batch in batches)
    doses = await farm_drench_doses(
        db,
        farm_id,
        [goat.id for goat in goats],
        since=earliest + timedelta(days=1),
        upto=date.max - timedelta(days=1),
    )
    for goat in goats:
        batch = by_batch.get(goat.purchase_batch_id or 0)
        bought = batch.date if batch is not None else earliest
        for dose in doses.get(goat.id, []):
            if dose.day <= bought:
                continue
            drenches.setdefault(goat.id, []).append(
                StoryDrench(
                    dose.day,
                    dose.event_id,
                    count_moving(dose),
                    protocol_drench(dose, batch.id if batch is not None else None),
                )
            )
    rows = (
        await db.execute(
            select(
                AnimalTestSample.id,
                AnimalTestSample.animal_id,
                AnimalTestSample.sampled_on,
                AnimalTestSample.task_id,
                AnimalTestSample.no_sample_reason,
                AnimalTestResult.result,
                AnimalTestResult.id,
                AnimalTestResult.resulted_on,
            )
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
                AnimalTestSample.farm_id == farm_id,
                AnimalTestSample.animal_id.in_([goat.id for goat in goats]),
                AnimalTestSample.kind == FEC,
                AnimalTestSample.voided_at.is_(None),
            )
            .order_by(AnimalTestSample.sampled_on, AnimalTestSample.id)
        )
    ).all()
    samples: dict[int, list[StorySample]] = {}
    for sample_id, animal_id, on, task_id, no_sample, result, result_id, resulted_on in rows:
        if animal_id is None:
            continue
        samples.setdefault(int(animal_id), []).append(
            StorySample(
                int(sample_id),
                on,
                int(task_id) if task_id is not None else None,
                no_sample is not None,
                str(result) if result is not None else None,
                int(result_id) if result_id is not None else None,
                resulted_on,
            )
        )
    return build_story(drenches, samples), goats


async def story_for_batch(
    db: AsyncSession, batch: PurchaseBatch
) -> tuple[CountStory, list[Animal], list[PurchaseBatch]]:
    """The story of the batch's arrival group: every batch of the farm bought
    on its day, occupied or not (repair 2: a batch that emptied keeps its
    goats' counts in the story, so its failing count still re-drenches the
    group and a goat's count after the re-drench still makes her meat only)."""
    from .quarantine_steps import arrival_day_batches

    group = await arrival_day_batches(db, batch)
    story, goats = await load_story(db, batch.farm_id, group)
    return story, goats, group


# ---------------------------------------------------------------------------
# The owed count asks
# ---------------------------------------------------------------------------
def _named(task: Task) -> dict[int, str]:
    args = task.title_args or {}
    ids = [item for item in args.get("animal_ids", []) if isinstance(item, int)]
    tags = [str(item) for item in args.get("tags", [])]
    return dict(zip(ids, tags, strict=False))


async def _count_tasks(db: AsyncSession, batch: PurchaseBatch) -> list[Task]:
    return list(
        (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == batch.farm_id,
                    Task.purchase_batch_id == batch.id,
                    Task.title_key.in_(sorted(COUNT_ASK_KEYS)),
                )
                .order_by(Task.id)
                .with_for_update()
            )
        ).scalars()
    )


def _lists(task: Task, animal_id: int) -> bool:
    if task.title_key == DUNG_COUNTS_KEY:
        return True
    return animal_id in _named(task)


def _sampled_through(story: GoatStory | None, task: Task) -> bool:
    return story is not None and any(sample.task_id == task.id for sample in story.samples)


def _pot_through(story: GoatStory, task: Task) -> bool:
    """Her own pot was taken through it (a 'no sample today' is none)."""
    return any(sample.task_id == task.id and not sample.no_sample for sample in story.samples)


def _skipped_by_person(task: Task) -> bool:
    """A person's skip of a count ask (IR8: honoured for the goats it asked);
    a system skip is a re-plan, never her decision."""
    return task.status == TaskStatus.SKIPPED.value and task.skipped_by_id is not None


async def settle_count_bars(
    db: AsyncSession,
    batch: PurchaseBatch,
    *,
    story: CountStory | None = None,
    goats: Sequence[Animal] | None = None,
) -> int:
    """IR2, R35: each goat of the batch, in the ward or not (a count resulted
    or corrected once she left it still decides), carries EGGS_AFTER_REDRENCH
    exactly while her count after her re-drench found eggs (repair 2). Returns
    how many goats' bars it changed."""
    from ..models.quarantine_results import BAR_EGGS_AFTER_REDRENCH
    from .bars import live_bar_sources, reconcile_bar
    from .quarantine_steps import free_goats

    if story is None or goats is None:
        story, goats, _group = await story_for_batch(db, batch)
    own = [goat for goat in goats if goat.purchase_batch_id == batch.id]
    standing = await live_bar_sources(
        db, batch.farm_id, [goat.id for goat in own], (BAR_EGGS_AFTER_REDRENCH,)
    )
    owed: dict[int, int | None] = {}
    for goat in own:
        eggs = story.eggs_after_redrench(goat.id)
        wanted = eggs.result_id if eggs is not None else None
        if standing.get((goat.id, BAR_EGGS_AFTER_REDRENCH)) != wanted:
            owed[goat.id] = wanted
    if not owed:
        return 0
    # A goat another request holds is written by the next settle (IR36).
    free = await free_goats(db, batch.farm_id, owed)
    changed = 0
    for goat in own:
        if goat.id in free:
            changed += await reconcile_bar(
                db, goat, BAR_EGGS_AFTER_REDRENCH, owed[goat.id], actor_id=None
            )
    return changed


def _tapped_on(task: Task, timezone_name: str) -> date | None:
    """The farm day a person closed the day-18 step by hand: its Done (round B
    keeps the scheduled step's bare Done), never before its due day, or a skip;
    None when nobody did."""
    if task.status in (TaskStatus.DONE.value, TaskStatus.VERIFIED.value):
        at = task.completed_at
    elif _skipped_by_person(task):
        at = task.skipped_at
    else:
        return None
    if at is None:
        return task.due_date
    return max(business_date(at, timezone_name), task.due_date)


async def _with_a_row(db: AsyncSession, tasks: Sequence[Task]) -> set[int]:
    """Those of these steps a sample row was ever saved through, voided ones
    included: their close was the form's, no decision about the other goats
    (repair 2; repair 5: a voided row does not turn it into one)."""
    if not tasks:
        return set()
    return {
        int(task_id)
        for task_id in (
            await db.execute(
                select(AnimalTestSample.task_id)
                .where(
                    AnimalTestSample.farm_id == tasks[0].farm_id,
                    AnimalTestSample.task_id.in_([task.id for task in tasks]),
                )
                .distinct()
            )
        ).scalars()
        if task_id is not None
    }


def _move_day_18(step: Task, batch: PurchaseBatch, floors: Sequence[date]) -> bool:
    """The day-18 step falls on the first day a goat of the batch can be counted
    (14 days after her drench), never before day 18. True when it moved."""
    protocol = QUARANTINE_STEP_BY_KEY[DUNG_COUNTS_KEY]
    day_18 = quarantine_step_due(batch, protocol.day or 0)
    due = max(day_18, min(floors)) if floors else day_18
    if step.due_date == due:
        return False
    moved = due != day_18
    title = QUARANTINE_DUNG_COUNTS_MOVED_TITLE if moved else protocol.title
    step.due_date = due
    step.title = f"[Batch #{batch.id}] {title}"
    args = {name: value for name, value in (step.title_args or {}).items() if name != "moved"}
    step.title_args = {
        **args,
        "day": quarantine_protocol_day(batch, due),
        "due_date": due.isoformat(),
        **({"moved": True} if moved else {}),
    }
    return True


async def settle_counts(
    db: AsyncSession, batch: PurchaseBatch, business_day: date
) -> tuple[list[int], int]:
    """The batch's count asks (``_settle_count_asks``) and each of its goats'
    meat-only bar after her count story (IR2: in the ward or not, repair 2).
    Returns the ids of the steps it booked or changed, and how many goats' bars
    changed."""
    story, goats, _group = await story_for_batch(db, batch)
    barred = await settle_count_bars(db, batch, story=story, goats=goats)
    return await _settle_count_asks(db, batch, business_day, story, goats), barred


@dataclass(frozen=True)
class _Count:
    """What one goat's count story asks: from which day (``floor``: 14 days after
    her latest drench; ``date.max`` while none stands), through which ask, and
    whether it is owed (not once she has been counted, or is meat only)."""

    goat: Animal
    own: GoatStory
    floor: date
    key: str
    owed: bool

    @property
    def why_not_here(self) -> str:
        """Why an ask that names her no longer fits."""
        if self.floor == date.max:
            return NO_DRENCH_SKIP_REASON
        if not self.owed:
            return COUNTED_SKIP_REASON
        return COUNT_MOVED_SKIP_REASON.format(date=self.floor.isoformat())


def _count_of(goat: Animal, story: CountStory, bars: Sequence[BarFact]) -> _Count:
    from ..models.quarantine_results import BAR_EGGS_AFTER_REDRENCH

    own = story.goats.get(goat.id) or GoatStory(goat.id)
    latest = own.latest_moving
    if latest is None:
        # Never drenched, or her drench was voided: nothing to count yet.
        return _Count(goat, own, date.max, COUNT_CATCH_UP_KEY, owed=False)
    floor = latest + _GAP
    counted = any(
        sample.usable and sample.on >= floor and own.valid(sample) for sample in own.samples
    )
    meat_only = any(bar.reason == BAR_EGGS_AFTER_REDRENCH for bar in bars)
    redrenched = story.redrench_dose.get(goat.id) == latest
    key = REDRENCH_COUNTS_KEY if redrenched else COUNT_CATCH_UP_KEY
    return _Count(goat, own, floor, key, not counted and not meat_only)


async def _settle_count_asks(
    db: AsyncSession,
    batch: PurchaseBatch,
    business_day: date,
    story: CountStory,
    goats: Sequence[Animal],
) -> list[int]:
    """Book each owed count ask of the batch's goats and take them off the
    asks that no longer fit (see the module docstring). Returns the ids of
    the steps it booked or changed."""
    from .bars import live_bars
    from .quarantine_steps import add_sourced_goat_step, retitle_step, system_skip, task_sources

    ward = [
        goat
        for goat in goats
        if goat.purchase_batch_id == batch.id
        and goat.status == AnimalStatus.ACTIVE.value
        and goat.current_bucket == Bucket.QUARANTINE.value
    ]
    if not ward:
        return []
    tasks = await _count_tasks(db, batch)
    bars = await live_bars(db, batch.farm_id, [goat.id for goat in ward])
    # Round B keeps the scheduled day-18 step's Done (round C makes it
    # form-only): a Done with no row ever saved through it, or a person's skip,
    # decided the first post-drench counts, so those goats are asked no count
    # catch-up. Repair 5: only of the goats whose own count was due by the day
    # it was tapped; the others are asked at their own drench day + 14. Repair
    # 2: it decided nothing about the counts after a re-drench (R35), which only
    # a later failing count of the arrival group asks: those are still owed.
    farm = await db.get(Farm, batch.farm_id)
    timezone_name = farm.timezone if farm is not None else "Asia/Kolkata"
    day_18 = [task for task in tasks if task.title_key == DUNG_COUNTS_KEY]
    through = await _with_a_row(db, day_18)
    by_hand = [
        on
        for task in day_18
        if task.id not in through and (on := _tapped_on(task, timezone_name)) is not None
    ]
    # The form (or a Done after it) closed the step without some goat's count:
    # she was missed that day, and is asked the next.
    closed_on = [
        on
        for task in day_18
        if task.id in through and (on := _tapped_on(task, timezone_name)) is not None
    ]
    changed: list[int] = []
    floors = [
        latest + _GAP
        for goat in ward
        if (own := story.goats.get(goat.id)) is not None
        and (latest := own.latest_moving) is not None
    ]
    for step in day_18:
        if (
            step.status == TaskStatus.PENDING.value
            and step.rejected_at is None
            and step.id not in through
            and _move_day_18(step, batch, floors)
        ):
            changed.append(step.id)
    counts = [_count_of(goat, story, bars.get(goat.id, [])) for goat in ward]
    # First every goat is taken off the PENDING count asks that no longer fit,
    # then each one no ask names any more is booked: one ask closes with the last
    # goat it still waited for, and leaves another without hers.
    for count in counts:
        for task in tasks:
            if task.status != TaskStatus.PENDING.value or not _lists(task, count.goat.id):
                continue
            if task.title_key == DUNG_COUNTS_KEY:
                continue
            if _sampled_through(count.own, task) or COUNTS_SOURCE not in task_sources(task):
                # Only the asks this settle booked are moved (a sampled one,
                # or one made by hand, stays as it is).
                continue
            if task.due_date >= count.floor and count.owed and task.title_key == count.key:
                continue
            named = _named(task)
            named.pop(count.goat.id, None)
            if not named:
                # Nobody with a sample through it is ever taken off, so an
                # emptied ask has nothing recorded on it.
                system_skip(task, count.why_not_here)
                changed.append(task.id)
                continue
            task.title_args = {
                **(task.title_args or {}),
                "animal_ids": list(named),
                "tags": list(named.values()),
            }
            retitle_step(task, batch)
            if all(_sampled_through(story.goats.get(other), task) for other in named):
                task.status = TaskStatus.DONE.value
                task.completed_at = utcnow()
                task.completed_by_id = None
                task.title_args = {**(task.title_args or {}), "system_note": SAMPLED_DONE_NOTE}
            changed.append(task.id)
    for count in counts:
        goat, own, floor, key = count.goat, count.own, count.floor, count.key
        # One she was marked 'no sample today' on waits for the others only.
        mine = [
            task
            for task in tasks
            if task.status == TaskStatus.PENDING.value
            and _lists(task, goat.id)
            and (_pot_through(own, task) or not _sampled_through(own, task))
        ]
        opted_out = any(floor <= on for on in by_hand)
        if not count.owed or (opted_out and key != REDRENCH_COUNTS_KEY):
            continue
        # The day-18 step, still PENDING, is her first post-drench ask.
        if key == COUNT_CATCH_UP_KEY and any(task.title_key == DUNG_COUNTS_KEY for task in mine):
            continue
        if any(task.title_key == key and task.due_date >= floor for task in mine):
            continue
        # IR8: a person's skip of a count ask at this floor stands in for her
        # count, a goat marked 'no sample today' on it included; nothing else
        # does (a Done or the form's close of a step with no sample of hers
        # through it never decided about her).
        honoured = any(
            task.due_date >= floor
            and _lists(task, goat.id)
            and not _pot_through(own, task)
            and _skipped_by_person(task)
            for task in tasks
        )
        if honoured:
            continue
        missed = [sample.on for sample in own.samples if not sample.usable and sample.on >= floor]
        missed += [on for on in closed_on if on >= floor]
        due = max(floor, business_day, *(day + timedelta(days=1) for day in missed))
        extra: dict[str, object] = {"not_before": floor.isoformat()}
        if key == REDRENCH_COUNTS_KEY:
            extra["after_redrench"] = True
        booked = await add_sourced_goat_step(
            db,
            batch,
            key,
            due,
            [(goat.id, goat.tag_number)],
            source=COUNTS_SOURCE,
            **extra,
        )
        if booked is not None:
            changed.append(booked.id)
            if booked not in tasks:
                tasks.append(booked)
    if changed:
        await db.flush()
    return changed


__all__ = [
    "COUNTED_SKIP_REASON",
    "COUNTS_SOURCE",
    "COUNT_ASK_KEYS",
    "COUNT_MOVED_SKIP_REASON",
    "NO_DRENCH_SKIP_REASON",
    "POST_DRENCH_COUNT_DAYS",
    "CountStory",
    "GoatStory",
    "StoryDrench",
    "StorySample",
    "build_story",
    "load_story",
    "settle_count_bars",
    "settle_counts",
    "story_for_batch",
]
