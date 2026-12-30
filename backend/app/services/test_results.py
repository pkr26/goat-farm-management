"""Quarantine test samples and results, and what each result sets going
(quarantine-v2 round B; plan design 8 and 11-14; repair 1: D1-D10).

A step that closes through the samples form (SAMPLES_FORM in
models/helpers QUARANTINE_STEPS, and the herd's ``herd_test_sample`` duty)
asks, per goat, for one kind of sample and its tests (``step_asks``, one ask
table ``goat_asks`` for a goat-list step and its herd twin). Every ask names
the first day a sample counts (``not_before``); the day-1 pooled baseline
also its last (``not_after``: the day before the first drench of any of its
goats, R4 'before any drench'). The samples form (``record_samples``) saves
every row: a sample, a pooled dung sample (its goats named), or 'no sample
today' with the reason, and may carry a result at once (an on-farm scan or
RBPT). A row sampled before its floor is refused (SAMPLE_NOT_DUE), a pool
after its window too (SAMPLE_TOO_LATE). A row that conflicts with the goat's
records is saved with an outcome note and a duty, never refused. The step
closes once every goat it asks is sampled or marked.

Results (``record_results``) are entered on the sample later; one live result
per sample and test. A correction voids the result (``void_result``) and
enters a new one on the same sample. A sample recorded for the wrong goat is
voided too (``void_sample``).

These writers only store the evidence. What it sets going is worked out by the
one settle step after every write (services/quarantine_settle, IR23): the next
sample of each chain, the treatments, the vet's looks and reports, the
brucellosis case and the breeding bars, her pregnancy, the worm counts and the
conditional drenches.

Work done before a goat left (IR35): the form takes every goat in the shed on
the day of the sample. One that left since is offered, never waited for, and a
duty the system closed because its goat left still takes the samples taken by
the day she left.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from sqlalchemy import and_, or_, select, union
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    QUARANTINE_STEP_BY_KEY,
    Animal,
    AnimalStatus,
    AnimalTestResult,
    AnimalTestSample,
    BreedingOutcome,
    BreedingRecord,
    Farm,
    KiddingRecord,
    PurchaseBatch,
    PurchasePurpose,
    QuarantineGoatCheck,
    QuarantineInspection,
    QuarantineStepClose,
    Task,
    TaskStatus,
    User,
    quarantine_step_due,
)
from ..models.helpers import (
    QUARANTINE_DRENCH_DAY,
    QUARANTINE_HANDLING_DAYS,
    QUARANTINE_LATER_HANDLING_DAYS,
)
from ..models.medicine_reference import ACARICIDES, TICK_FEVER_DRUGS
from ..models.quarantine_results import (
    BAR_BRUCELLOSIS_POSITIVE,
    BLOOD_SMEAR,
    CONFIRMATION_TESTS,
    FEC,
    FEC_POOL_MAX,
    FEC_POOLED,
    FROZEN_WAIT_TESTS,
    INCONCLUSIVE,
    INSPECTION_ARRIVAL,
    INSPECTION_VET_VISIT,
    JOHNES_FAECES,
    JOHNES_POOL_MAX,
    NEGATIVE,
    NOT_SURE,
    OPEN,
    POSITIVE,
    PREGNANCY_SCAN,
    PREGNANT,
    SAMPLE_FAILED,
    SERUM,
    SKIN_SCRAPING,
    SMEAR_ORGANISMS,
    TEST_BLOOD_SMEAR,
    TEST_FEC,
    TEST_JOHNES_ELISA,
    TEST_JOHNES_PCR,
    TEST_PREGNANCY_SCAN,
    TEST_RBPT,
    TEST_SKIN_SCRAPING,
    TESTS_BY_KIND,
)
from ..utils import add_months, business_date, utcnow
from ._common import _clear_task_rejection
from .bars import live_bar_sources
from .quarantine_counts import POST_DRENCH_COUNT_DAYS as POST_DRENCH_COUNT_DAYS
from .quarantine_steps import (
    ANSWERED_CLOSURE,
    farm_drench_doses,
    goats_gone,
    goats_left_since,
    quarantine_dob,
    quarantine_goats,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
# R39: the brucellosis cohort (and OD-19's Johne's cohort): every female 6
# months or older and every intact male 6 months or older kept as a sire.
BRUCELLOSIS_TEST_MIN_AGE_MONTHS = 6
# R19 (2): the day-30 scan lists every female 3 months or older (unknown age
# included: the bought-female possible-pregnancy line).
SCAN_MIN_AGE_MONTHS = 3
# R40 (2), R42: two negatives 30 or more days apart.
BRUCELLOSIS_RETEST_MIN_DAYS = 30
# R20 (5): a not-sure scan is repeated 14 or more days later.
RESCAN_AFTER_DAYS = 14
# R20 (2): a transabdominal open scan certifies only 45+ days after her last
# possible service (MSD: transabdominal is most accurate after 45 days).
TRANSABDOMINAL_OPEN_MIN_DAYS = 45
# R20 (2), the purchase clause's floor (vaccine_deferrals
# PURCHASE_OPEN_SCAN_MIN_DAY): a purchase's open scan counts from quarantine
# day 30 (purchase + 29).
PURCHASE_OPEN_SCAN_MIN_DAY = 30
# R59 (2), DAHD SVTG 4.14: mange treatments 14 days apart, up to 4.
MANGE_TREATMENT_REPEAT_DAYS = 14
MANGE_MAX_TREATMENTS = 4
# R58 (2): the skin treatment is repeated 14 days after the latest dose day.
SKIN_TREATMENT_REPEAT_DAYS = 14
# The fluke drench on day 18, the re-drench on day 25 (R16, R18).
FLUKE_DRENCH_DAY = 18
REDRENCH_DAY = 25
# How far the handling-day walk looks for a free drench day.
_HANDLING_WALK_LIMIT_DAY = 160

FLUKE_DRENCH_KEY = "quarantine_fluke_drench"
REDRENCH_KEY = "quarantine_redrench"
REDRENCH_COUNTS_KEY = "quarantine_redrench_counts"
COUNT_CATCH_UP_KEY = "quarantine_count_catch_up"
RESAMPLE_KEY = "quarantine_resample"
RESCAN_KEY = "quarantine_rescan"
DUNG_SAMPLE_KEY = "quarantine_dung_sample"
DUNG_COUNTS_KEY = "quarantine_dung_counts"
VET_VISIT_KEY = "quarantine_vet_visit"
SKIN_SCRAPING_KEY = "quarantine_skin_scraping"
BLOOD_SMEAR_KEY = "quarantine_blood_smear"
RBPT_KEY = "quarantine_brucellosis_rbpt"
CONFIRM_KEY = "quarantine_brucellosis_confirm"
RECONFIRM_KEY = "quarantine_brucellosis_reconfirm"
RETEST_KEY = "quarantine_brucellosis_retest"
JOHNES_RETEST_KEY = "quarantine_johnes_retest"
SKIN_TREATMENT_KEY = "quarantine_skin_treatment"
SKIN_REPEAT_KEY = "quarantine_skin_repeat"
SKIN_REPEAT_LATE_KEY = "quarantine_skin_repeat_late"
MANGE_TREATMENT_KEY = "quarantine_mange_treatment"
MANGE_REPEAT_KEY = "quarantine_mange_repeat"
TICK_FEVER_TREATMENT_KEY = "quarantine_tick_fever_treatment"

# The herd's (and a released goat's) duties: animal-linked unless the work
# outlives her (a report), never batch-linked.
HERD_TEST_SAMPLE_KEY = "herd_test_sample"
BRUCELLOSIS_ISOLATE_KEY = "brucellosis_isolate"
BRUCELLOSIS_DVO_REPORT_KEY = "brucellosis_dvo_report"
BRUCELLOSIS_HOME_HERD_TEST_KEY = "brucellosis_home_herd_test"
JOHNES_REPORT_KEY = "johnes_report"
JOHNES_SEGREGATE_KEY = "johnes_segregate"
JOHNES_SOURCE_GOATS_KEY = "johnes_source_goats"
SCAN_REVIEW_KEY = "quarantine_scan_review"
RECORD_PREGNANCY_OWNER_KEY = "quarantine_record_pregnancy_owner"
MANGE_VET_REVIEW_KEY = "quarantine_mange_vet_review"
FINDING_VET_KEY = "quarantine_finding_vet"
FEVER_VET_KEY = "quarantine_fever_vet"
KID_SCOURS_VET_KEY = "quarantine_kid_scours_vet"
SEPARATE_MALE_KEY = "quarantine_separate_male"
FOOTBATH_KEY = "quarantine_footbath"
CONFIRMATION_ASK_KEYS: frozenset[str] = frozenset({CONFIRM_KEY, RECONFIRM_KEY})

# The most samples one farm's 'Waiting for the lab' list shows.
WAITING_SAMPLES_LIMIT = 1000
# The duties closed because their goat left are offered there for as long, and
# as many, as somebody may still type a sample taken before (IR35).
LATE_DUTY_DAYS = 30
LATE_DUTIES_LIMIT = 200

# Every duty the samples form closes.
SAMPLE_STEP_KEYS: frozenset[str] = frozenset(
    key
    for key, step in QUARANTINE_STEP_BY_KEY.items()
    if step.close == QuarantineStepClose.SAMPLES_FORM
)
SAMPLE_FORM_KEYS: frozenset[str] = SAMPLE_STEP_KEYS | {
    HERD_TEST_SAMPLE_KEY,
    BRUCELLOSIS_HOME_HERD_TEST_KEY,
}
# The scheduled sample steps keep their Done in round B (round C makes every
# form duty form-only, with the release form and the test conversion); the
# samples form closes them too, and their duty links it.
SCHEDULED_SAMPLE_KEYS: frozenset[str] = frozenset({DUNG_SAMPLE_KEY, DUNG_COUNTS_KEY, VET_VISIT_KEY})
# The treatment steps (R58, R59, R61): Done needs a live treatment of the
# step's evidence for every goat listed (TREATMENT_RECORD_REQUIRED; the full
# rule, route and spacing included: services/quarantine_treatments
# TREATMENT_EVIDENCE). Mange: the vet's ivermectin injection (R59 (2)); tick
# fever: buparvaquone, diminazene, imidocarb or oxytetracycline (DAHD SVTG
# 4.2), matched to the smear's organism.
TREATMENT_STEP_SUBSTANCES: Mapping[str, tuple[str, ...]] = {
    SKIN_TREATMENT_KEY: ACARICIDES,
    SKIN_REPEAT_KEY: ACARICIDES,
    SKIN_REPEAT_LATE_KEY: ACARICIDES,
    MANGE_TREATMENT_KEY: ("ivermectin",),
    MANGE_REPEAT_KEY: ("ivermectin",),
    TICK_FEVER_TREATMENT_KEY: (*TICK_FEVER_DRUGS, "oxytetracycline"),
}
WARD_TREATMENT_KEYS: frozenset[str] = frozenset({SKIN_TREATMENT_KEY, SKIN_REPEAT_KEY})


class SampleInputError(ValueError):
    """422: the samples or results do not fit the step or the sample."""


class SampleConflictError(ValueError):
    """409: the step or sample changed (stale form, a result already live)."""


class SampleForbiddenError(ValueError):
    """403: only the owner may do this (keep a Johne's sample frozen)."""


class SampleNotDueError(SampleInputError):
    """422 SAMPLE_NOT_DUE: a goat's sample taken before its floor (a
    post-drench count before 14 days, a second serology before 30, a re-scan
    before 14)."""

    def __init__(self, tag: str, earliest: date | None) -> None:
        super().__init__(
            f"Too early for {tag}'s sample: "
            + (
                f"take it on or after {earliest.isoformat()}"
                if earliest is not None
                else "a worm count is taken 14 days after her drench"
            )
        )
        self.tag = tag
        self.earliest = earliest


class SampleListChangedError(SampleConflictError):
    """409 SAMPLE_LIST_CHANGED: rows for goats this duty does not ask on that
    day (already sampled, or not there then), by ear tag."""

    def __init__(self, tags: Sequence[str]) -> None:
        named = f" of {', '.join(tags)}" if tags else ""
        super().__init__(f"This duty no longer asks the sample{named} on that day: reload the form")
        self.tags = list(tags)


class PoolBeforeDrenchError(SampleInputError):
    """422 POOL_BEFORE_DRENCH_REQUIRED: a pooled dung sample taken on the
    drench day itself says whether it was taken before the drench (R4 'before
    any drench'): it is asked, never guessed."""

    def __init__(self) -> None:
        super().__init__(
            "This dung was taken on the drench day: say whether it was taken before the drench"
        )


class SampleTooLateError(SampleInputError):
    """422 SAMPLE_TOO_LATE: the pooled baseline sampled after its window (on
    or after the batch's first drench)."""

    def __init__(self, until: date) -> None:
        super().__init__(
            "The pooled dung sample is taken before any drench: it counts only when taken on or "
            f"before {until.isoformat()}; mark it 'no sample today' instead"
        )
        self.until = until


# ---------------------------------------------------------------------------
# Who a step asks for what
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SampleAsk:
    """One sample a step asks for: of one goat (``animal_id``), or a pool of
    the batch (``animal_id`` None: pick ``pool_size`` of ``pool_candidates``).
    ``tests`` are asked, all of them; ``choices`` are alternatives (one at
    least: iELISA or CFT), beside ``tests`` when both are named; ``optional`` may
    be asked too (the Johne's ELISA on the day-30 serum when a lab returns it
    within 14 days). ``not_before``: the first day a sample counts;
    ``not_after``: a pool's last."""

    animal_id: int | None
    tag: str
    kind: str
    tests: tuple[str, ...] = ()
    choices: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()
    pool_candidates: tuple[int, ...] = ()
    pool_size: int = 0
    pool_tags: tuple[str, ...] = ()
    not_before: date | None = None
    not_after: date | None = None
    # Repair 5 (IR35): she left the shed after the day asked about: her row may
    # be entered, and is never waited for.
    left: bool = False
    # A pool's goats that left since (they may be named, never must be), and
    # the drench day: dung taken on it says whether it was taken before the
    # drench (R4).
    pool_left: tuple[int, ...] = ()
    drench_on: date | None = None

    @property
    def allowed(self) -> frozenset[str]:
        return frozenset((*self.tests, *self.choices, *self.optional))

    @property
    def default_tests(self) -> list[str]:
        """What a row that names no test is sent for: every test asked and the
        first of the alternatives."""
        return [*self.tests, *self.choices[:1]]


def in_brucellosis_cohort(animal: Animal, batch: PurchaseBatch | None, on: date) -> bool:
    """R39: a female 6 months or older, or an intact male 6 months or older
    kept as a sire (retain_as_sire, or bought as a breeding sire), judged on
    ``on``; a goat of unknown age (R28) counts as 6 months or older."""
    dob = quarantine_dob(animal)
    old = dob is None or dob <= add_months(on, -BRUCELLOSIS_TEST_MIN_AGE_MONTHS)
    if not old:
        return False
    if animal.sex == "F":
        return True
    return bool(animal.retain_as_sire) or (
        batch is not None and batch.purpose == PurchasePurpose.BREEDING_SIRE.value
    )


def in_scan_list(animal: Animal, on: date) -> bool:
    """R19 (2): every female 3 months or older (or of unknown age)."""
    if animal.sex != "F":
        return False
    dob = quarantine_dob(animal)
    return dob is None or dob <= add_months(on, -SCAN_MIN_AGE_MONTHS)


def _named_goats(task: Task) -> dict[int, str]:
    args = task.title_args or {}
    ids = [item for item in args.get("animal_ids", []) if isinstance(item, int)]
    tags = [str(item) for item in args.get("tags", [])]
    return dict(zip(ids, tags, strict=False))


def _asked_goats(task: Task, left: Collection[int]) -> set[int]:
    """The goats this duty asks, and those of ``left`` it asked until they left
    the shed."""
    return {*_named_goats(task), *(set(goats_gone(task)) & set(left))}


def _iso(value: object) -> date | None:
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _str_tuple(raw: object) -> tuple[str, ...]:
    if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        return tuple(str(item) for item in raw)
    return ()


def task_ask_key(task: Task) -> str | None:
    """The protocol step key a sample duty stands for: its own title key, or
    a herd duty's ``ask_key`` (its goat-list twin)."""
    if task.title_key == HERD_TEST_SAMPLE_KEY:
        raw = (task.title_args or {}).get("ask_key")
        return str(raw) if isinstance(raw, str) else None
    return task.title_key


def goat_asks(key: str, animal_id: int, tag: str, args: Mapping[str, object]) -> list[SampleAsk]:
    """IR21: the one ask table of a goat-list sample step and its herd twin
    (``args``: the duty's title_args)."""
    floor = _iso(args.get("not_before"))
    if key == JOHNES_RETEST_KEY:
        asks = [SampleAsk(animal_id, tag, JOHNES_FAECES, (TEST_JOHNES_PCR,), not_before=floor)]
        if args.get("with_elisa"):
            asks.append(SampleAsk(animal_id, tag, SERUM, (TEST_JOHNES_ELISA,), not_before=floor))
        return asks
    if key == RBPT_KEY:
        # The second blood of a swollen testicle needs its confirmation on the
        # same serum (R43): one of iELISA and CFT is required, not offered.
        choices = CONFIRMATION_TESTS if args.get("confirm") else ()
        return [SampleAsk(animal_id, tag, SERUM, (TEST_RBPT,), choices=choices, not_before=floor)]
    if key in CONFIRMATION_ASK_KEYS:
        return [
            SampleAsk(
                animal_id,
                tag,
                SERUM,
                (),
                choices=CONFIRMATION_TESTS,
                optional=(TEST_RBPT,),
                not_before=floor,
            )
        ]
    if key == RETEST_KEY:
        return [SampleAsk(animal_id, tag, SERUM, (TEST_RBPT,), not_before=floor)]
    if key == RESCAN_KEY:
        return [SampleAsk(animal_id, tag, PREGNANCY_SCAN, (TEST_PREGNANCY_SCAN,), not_before=floor)]
    if key == SKIN_SCRAPING_KEY:
        return [SampleAsk(animal_id, tag, SKIN_SCRAPING, (TEST_SKIN_SCRAPING,), not_before=floor)]
    if key == BLOOD_SMEAR_KEY:
        return [SampleAsk(animal_id, tag, BLOOD_SMEAR, (TEST_BLOOD_SMEAR,), not_before=floor)]
    if key in (REDRENCH_COUNTS_KEY, COUNT_CATCH_UP_KEY):
        return [SampleAsk(animal_id, tag, FEC, (TEST_FEC,), not_before=floor)]
    kind = str(args.get("kind") or SERUM)
    tests = _str_tuple(args.get("tests")) or TESTS_BY_KIND.get(kind, ())[:1]
    optional = _str_tuple(args.get("optional"))
    return [_ask_for(animal_id, tag, kind, tests, optional=optional, not_before=floor)]


def _ask_for(
    animal_id: int,
    tag: str,
    kind: str,
    tests: tuple[str, ...],
    *,
    optional: tuple[str, ...] = (),
    not_before: date | None = None,
) -> SampleAsk:
    if kind == SERUM and tests and set(tests) <= set(CONFIRMATION_TESTS):
        return SampleAsk(
            animal_id,
            tag,
            SERUM,
            (),
            choices=CONFIRMATION_TESTS,
            optional=optional,
            not_before=not_before,
        )
    return SampleAsk(animal_id, tag, kind, tests, optional=optional, not_before=not_before)


async def pool_window_end(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], purchase_date: date
) -> date | None:
    """IR20: the last day a pooled baseline counts: the day before the first
    live farm drench of any of ``animal_ids`` (None while none is drenched)."""
    doses = await farm_drench_doses(
        db,
        farm_id,
        list(animal_ids),
        since=purchase_date + timedelta(days=1),
        upto=date.max - timedelta(days=1),
    )
    days = [dose.day for own in doses.values() for dose in own]
    return min(days) - timedelta(days=1) if days else None


async def step_asks(
    db: AsyncSession, task: Task, day: date, *, there_on: date | None = None
) -> list[SampleAsk]:
    """What ``task`` asks for on ``day``, in goat id order (the pool first).
    ``there_on``: the day the samples were taken: also the goats that were
    there that day and left since (IR35)."""
    key = task.title_key or ""
    if key == HERD_TEST_SAMPLE_KEY:
        return await _herd_asks(db, task, there_on)
    if key == BRUCELLOSIS_HOME_HERD_TEST_KEY:
        from .home_herd import home_herd_goats

        return [
            SampleAsk(goat.id, goat.tag_number, SERUM, (TEST_RBPT,))
            for goat in await home_herd_goats(db, task, day)
        ]
    if key not in SAMPLE_STEP_KEYS or task.purchase_batch_id is None:
        return []
    batch = await db.get(PurchaseBatch, task.purchase_batch_id)
    if batch is None:
        return []
    goats = await quarantine_goats(db, task.farm_id, batch.id)
    gone = (
        await goats_left_since(db, task.farm_id, batch.id, there_on) if there_on is not None else []
    )
    if not gone:
        return await _asks_of(db, task, batch, goats, day)
    left = {goat.id for goat in gone}
    everyone = sorted([*goats, *gone], key=lambda goat: goat.id)
    return [
        replace(ask, left=ask.animal_id in left)
        if ask.animal_id is not None
        else replace(
            ask,
            # The pool's size comes from the goats still there.
            pool_size=min(ask.pool_size, max(1, len(goats))),
            pool_left=tuple(goat for goat in ask.pool_candidates if goat in left),
        )
        for ask in await _asks_of(db, task, batch, everyone, day, left)
    ]


async def _herd_asks(db: AsyncSession, task: Task, there_on: date | None) -> list[SampleAsk]:
    """A herd duty's asks of its one goat: by its goat-list twin's table
    (``ask_key``), or its own kind and tests."""
    animal = await db.get(Animal, task.animal_id) if task.animal_id is not None else None
    if animal is None:
        return []
    left = animal.status != AnimalStatus.ACTIVE.value
    if left and not (
        there_on is not None and animal.status_date is not None and there_on <= animal.status_date
    ):
        return []
    args = task.title_args or {}
    ask_key = task_ask_key(task)
    if ask_key is not None and ask_key != HERD_TEST_SAMPLE_KEY:
        asks = goat_asks(ask_key, animal.id, animal.tag_number, args)
    else:
        asks = [
            _ask_for(
                animal.id,
                animal.tag_number,
                str(args.get("kind") or SERUM),
                _str_tuple(args.get("tests")) or (TEST_RBPT,),
                optional=_str_tuple(args.get("optional")),
                not_before=_iso(args.get("not_before")),
            )
        ]
    return [replace(ask, left=left) for ask in asks]


async def asks_not_due(db: AsyncSession, task: Task, day: date) -> list[SampleAsk]:
    """R16 (1), repair 5: the goats of the day-18 count step whose 14 days
    since the drench are not up on ``day``, each with her first day: the form
    says when, never that everything is recorded."""
    if task.title_key != DUNG_COUNTS_KEY or task.purchase_batch_id is None:
        return []
    batch = await db.get(PurchaseBatch, task.purchase_batch_id)
    if batch is None:
        return []
    from .quarantine_counts import story_for_batch

    story, _goats, _group = await story_for_batch(db, batch)
    waiting: list[SampleAsk] = []
    for goat in await quarantine_goats(db, task.farm_id, batch.id):
        own = story.goats.get(goat.id)
        latest = own.latest_moving if own is not None else None
        if latest is None or latest + timedelta(days=POST_DRENCH_COUNT_DAYS) <= day:
            continue
        waiting.append(
            SampleAsk(
                goat.id,
                goat.tag_number,
                FEC,
                (TEST_FEC,),
                not_before=latest + timedelta(days=POST_DRENCH_COUNT_DAYS),
            )
        )
    return waiting


async def _pool_days(
    db: AsyncSession, batch: PurchaseBatch, animal_ids: Sequence[int]
) -> tuple[date | None, date]:
    """(a pooled baseline's last whole day, the drench day itself): the day
    before the first live drench of any of these goats, and that day (the
    protocol's own while none is drenched)."""
    end = await pool_window_end(db, batch.farm_id, animal_ids, batch.date)
    first = end + timedelta(days=1) if end is not None else None
    return end, first or quarantine_step_due(batch, QUARANTINE_DRENCH_DAY)


async def _asks_of(
    db: AsyncSession,
    task: Task,
    batch: PurchaseBatch,
    goats: Sequence[Animal],
    day: date,
    left: Collection[int] = (),
) -> list[SampleAsk]:
    """The asks of a batch's sample step over ``goats`` (``left``: those of them
    that are in the shed no more)."""
    key = task.title_key or ""
    if key == DUNG_SAMPLE_KEY:
        asks: list[SampleAsk] = []
        if goats:
            end, drench_on = await _pool_days(db, batch, [goat.id for goat in goats])
            asks.append(
                SampleAsk(
                    None,
                    "",
                    FEC_POOLED,
                    (TEST_FEC,),
                    pool_candidates=tuple(goat.id for goat in goats),
                    pool_size=min(FEC_POOL_MAX, len(goats)),
                    pool_tags=tuple(goat.tag_number for goat in goats),
                    not_before=batch.date,
                    not_after=end,
                    drench_on=drench_on,
                )
            )
        asks.extend(
            SampleAsk(
                goat.id, goat.tag_number, JOHNES_FAECES, (TEST_JOHNES_PCR,), not_before=batch.date
            )
            for goat in goats
            if in_brucellosis_cohort(goat, batch, day)
        )
        return asks
    if key in (DUNG_COUNTS_KEY, REDRENCH_COUNTS_KEY, COUNT_CATCH_UP_KEY):
        from .quarantine_counts import story_for_batch

        story, _goats, _group = await story_for_batch(db, batch)
        named = _asked_goats(task, left)
        found: list[SampleAsk] = []
        for goat in goats:
            if key != DUNG_COUNTS_KEY and goat.id not in named:
                continue
            own = story.goats.get(goat.id)
            floor = own.floor_on(day) if own is not None else None
            if key == DUNG_COUNTS_KEY and (floor is None or floor > day):
                continue
            found.append(
                SampleAsk(
                    goat.id,
                    goat.tag_number,
                    FEC,
                    (TEST_FEC,),
                    not_before=floor or _iso((task.title_args or {}).get("not_before")),
                )
            )
        return found
    if key == VET_VISIT_KEY:
        asks = []
        # A goat the laboratory confirmed positive is never bled again (IR28).
        confirmed = {
            goat_id
            for goat_id, reason in await live_bar_sources(
                db, task.farm_id, [goat.id for goat in goats], [BAR_BRUCELLOSIS_POSITIVE]
            )
            if reason == BAR_BRUCELLOSIS_POSITIVE
        }
        for goat in goats:
            if goat.id not in confirmed and in_brucellosis_cohort(goat, batch, day):
                asks.append(
                    SampleAsk(
                        goat.id,
                        goat.tag_number,
                        SERUM,
                        (TEST_RBPT,),
                        optional=(TEST_JOHNES_ELISA,),
                        not_before=task.due_date,
                    )
                )
            if in_scan_list(goat, day):
                asks.append(
                    SampleAsk(
                        goat.id,
                        goat.tag_number,
                        PREGNANCY_SCAN,
                        (TEST_PREGNANCY_SCAN,),
                        not_before=task.due_date,
                    )
                )
        return asks
    named = _asked_goats(task, left)
    here = [goat for goat in goats if goat.id in named]
    args = task.title_args or {}
    if key == RESAMPLE_KEY and str(args.get("kind") or "") == FEC_POOLED:
        if not here:
            return []
        end, drench_on = await _pool_days(db, batch, [goat.id for goat in goats])
        return [
            SampleAsk(
                None,
                "",
                FEC_POOLED,
                (TEST_FEC,),
                pool_candidates=tuple(goat.id for goat in here),
                pool_size=min(FEC_POOL_MAX, len(here)),
                pool_tags=tuple(goat.tag_number for goat in here),
                not_before=batch.date,
                not_after=end,
                drench_on=drench_on,
            )
        ]
    return [ask for goat in here for ask in goat_asks(key, goat.id, goat.tag_number, args)]


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------
def live_sample() -> Any:
    return AnimalTestSample.voided_at.is_(None)


def live_result() -> Any:
    return AnimalTestResult.voided_at.is_(None)


async def step_samples(db: AsyncSession, task: Task) -> list[AnimalTestSample]:
    """The live samples recorded through ``task``, oldest first."""
    return list(
        (
            await db.execute(
                select(AnimalTestSample)
                .where(
                    AnimalTestSample.farm_id == task.farm_id,
                    AnimalTestSample.task_id == task.id,
                    live_sample(),
                )
                .order_by(AnimalTestSample.id)
            )
        ).scalars()
    )


def _satisfies(sample: AnimalTestSample, ask: SampleAsk) -> bool:
    if sample.kind != ask.kind:
        return False
    if ask.animal_id is None:
        return sample.animal_id is None
    if sample.animal_id == ask.animal_id:
        return True
    # The owner's priced Johne's pool covers each goat it names (OD-19 part 2).
    return sample.animal_id is None and ask.animal_id in (sample.pool_animal_ids or [])


def open_asks(asks: Sequence[SampleAsk], samples: Sequence[AnimalTestSample]) -> list[SampleAsk]:
    """The asks no live sample (or 'no sample today' row) of the step answers."""
    return [ask for ask in asks if not any(_satisfies(sample, ask) for sample in samples)]


async def pending_result_goats(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], batch_id: int | None
) -> dict[int, list[str]]:
    """The tests asked of these goats' live samples (and of the batch's
    pooled samples, keyed 0) that have no live result yet: the batch release
    waits for them (round B; round C: per goat, BRUCELLOSIS_PENDING,
    COUNT_PENDING, JOHNES_PENDING). A Johne's test on a sample kept frozen
    (no lab yet) never waits (OD-19 part 9), except for a goat whose Johne's
    ELISA is positive with no PCR of hers read (repair 4: only a PCR decides,
    part 3, so her stored sample is tested and she waits for it)."""
    conditions: list[ColumnElement[bool]] = [
        AnimalTestSample.animal_id.in_(sorted(set(animal_ids)) or [0])
    ]
    if batch_id is not None:
        conditions.append(
            and_(
                AnimalTestSample.animal_id.is_(None),
                AnimalTestSample.purchase_batch_id == batch_id,
            )
        )
    samples = list(
        (
            await db.execute(
                select(AnimalTestSample).where(
                    AnimalTestSample.farm_id == farm_id,
                    or_(*conditions),
                    live_sample(),
                    AnimalTestSample.no_sample_reason.is_(None),
                )
            )
        ).scalars()
    )
    if not samples:
        return {}
    resulted: dict[int, set[str]] = {}
    for sample_id, test in (
        await db.execute(
            select(AnimalTestResult.sample_id, AnimalTestResult.test).where(
                AnimalTestResult.farm_id == farm_id,
                AnimalTestResult.sample_id.in_([sample.id for sample in samples]),
                live_result(),
            )
        )
    ).all():
        resulted.setdefault(int(sample_id), set()).add(str(test))
    unread = await _elisa_positive_unread(
        db, farm_id, [sample.animal_id for sample in samples if sample.stored_frozen]
    )
    pending: dict[int, list[str]] = {}
    for sample in samples:
        done = resulted.get(sample.id, set())
        for test in sample.tests_requested or []:
            if test in done:
                continue
            if (
                sample.stored_frozen
                and test in FROZEN_WAIT_TESTS
                and sample.animal_id not in unread
            ):
                continue
            pending.setdefault(sample.animal_id or 0, []).append(str(test))
    return pending


async def _elisa_positive_unread(
    db: AsyncSession, farm_id: int, animal_ids: Iterable[int | None]
) -> set[int]:
    """Those of these goats with a live positive Johne's ELISA and no PCR of
    their own that gave an answer, positive or negative (repair 4)."""
    ids = sorted({animal_id for animal_id in animal_ids if animal_id is not None})
    if not ids:
        return set()
    positive: set[int] = set()
    read: set[int] = set()
    for animal_id, test, outcome in (
        await db.execute(
            select(AnimalTestSample.animal_id, AnimalTestResult.test, AnimalTestResult.result)
            .join(
                AnimalTestResult,
                and_(
                    AnimalTestResult.farm_id == AnimalTestSample.farm_id,
                    AnimalTestResult.sample_id == AnimalTestSample.id,
                ),
            )
            .where(
                AnimalTestSample.farm_id == farm_id,
                AnimalTestSample.animal_id.in_(ids),
                AnimalTestResult.test.in_(sorted(JOHNES_TESTS)),
                AnimalTestResult.result.in_([POSITIVE, NEGATIVE]),
                live_sample(),
                live_result(),
            )
        )
    ).all():
        if animal_id is None:
            continue
        if test == TEST_JOHNES_PCR:
            read.add(int(animal_id))
        elif outcome == POSITIVE:
            positive.add(int(animal_id))
    return positive - read


BRUCELLOSIS_TESTS: frozenset[str] = frozenset({TEST_RBPT, *CONFIRMATION_TESTS})
JOHNES_TESTS: frozenset[str] = frozenset({TEST_JOHNES_PCR, TEST_JOHNES_ELISA})


async def certifying_open_scans(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int]
) -> dict[int, list[date]]:
    """R20 (2): the days these bought females were scanned open in a way that
    certifies them open (so the possible-pregnancy guard lifts and her goat
    pox is owed in quarantine): from quarantine day 30 (purchase + 29, the
    purchase clause's own floor, repair 1), a TRANSRECTAL OPEN scan, or a
    TRANSABDOMINAL one at least 45 days after her purchase (her last possible
    service), with the sexes kept apart (her batch's live arrival check said
    so, and a live day-30 vet visit on or before the scan confirmed it) and
    no conception after the purchase in her batch (no live PREGNANT scan
    implying a service on or after the purchase date). A not-sure scan never
    certifies."""
    ids = sorted(set(animal_ids))
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(
                AnimalTestSample.animal_id,
                AnimalTestSample.sampled_on,
                AnimalTestSample.purchase_batch_id,
                AnimalTestResult.scan_route,
                Animal.purchase_date,
                Animal.purchase_batch_id,
            )
            .join(
                AnimalTestResult,
                and_(
                    AnimalTestResult.farm_id == AnimalTestSample.farm_id,
                    AnimalTestResult.sample_id == AnimalTestSample.id,
                ),
            )
            .join(
                Animal,
                and_(
                    Animal.farm_id == AnimalTestSample.farm_id,
                    Animal.id == AnimalTestSample.animal_id,
                ),
            )
            .where(
                AnimalTestSample.farm_id == farm_id,
                AnimalTestSample.animal_id.in_(ids),
                AnimalTestSample.kind == PREGNANCY_SCAN,
                AnimalTestResult.test == TEST_PREGNANCY_SCAN,
                AnimalTestResult.result == OPEN,
                Animal.purchase_batch_id.is_not(None),
                live_sample(),
                live_result(),
            )
        )
    ).all()
    if not rows:
        return {}
    batch_ids = sorted({int(row[5]) for row in rows if row[5] is not None})
    apart = await _sexes_apart_days(db, farm_id, batch_ids)
    broken = await _post_purchase_conceptions(db, farm_id, batch_ids)
    found: dict[int, list[date]] = {}
    for animal_id, sampled_on, _sample_batch, route, purchased, batch_id in rows:
        if animal_id is None or batch_id is None or purchased is None:
            continue
        if sampled_on < purchased + timedelta(days=PURCHASE_OPEN_SCAN_MIN_DAY - 1):
            continue
        if int(batch_id) in broken:
            continue
        arrival_ok, visits_ok = apart.get(int(batch_id), (False, ()))
        if not arrival_ok or not any(visit <= sampled_on for visit in visits_ok):
            continue
        if route == "TRANSRECTAL" or (
            route == "TRANSABDOMINAL"
            and sampled_on >= purchased + timedelta(days=TRANSABDOMINAL_OPEN_MIN_DAYS)
        ):
            found.setdefault(int(animal_id), []).append(sampled_on)
    return {animal_id: sorted(days) for animal_id, days in found.items()}


async def _sexes_apart_days(
    db: AsyncSession, farm_id: int, batch_ids: Sequence[int]
) -> dict[int, tuple[bool, tuple[date, ...]]]:
    """Per batch: whether its live arrival check said the sexes were kept
    apart, and the days of its live vet visits that confirmed it (a visit
    that found them together breaks every later scan: none after it counts)."""
    if not batch_ids:
        return {}
    arrival: dict[int, bool] = {}
    visits: dict[int, list[tuple[date, bool]]] = {}
    for batch_id, kind, on, apart in (
        await db.execute(
            select(
                QuarantineInspection.purchase_batch_id,
                QuarantineInspection.kind,
                QuarantineInspection.inspected_on,
                QuarantineInspection.sexes_apart,
            ).where(
                QuarantineInspection.farm_id == farm_id,
                QuarantineInspection.purchase_batch_id.in_(list(batch_ids)),
                QuarantineInspection.voided_at.is_(None),
            )
        )
    ).all():
        if kind == INSPECTION_ARRIVAL:
            arrival[int(batch_id)] = bool(apart)
        elif kind == INSPECTION_VET_VISIT:
            visits.setdefault(int(batch_id), []).append((on, bool(apart)))
    out: dict[int, tuple[bool, tuple[date, ...]]] = {}
    for batch_id in batch_ids:
        own = sorted(visits.get(batch_id, []))
        if any(not ok for _on, ok in own):
            out[batch_id] = (False, ())
            continue
        out[batch_id] = (arrival.get(batch_id, False), tuple(on for on, _ok in own))
    return out


async def _post_purchase_conceptions(
    db: AsyncSession, farm_id: int, batch_ids: Sequence[int]
) -> set[int]:
    """The batches with a live PREGNANT scan implying a service on or after
    the goat's purchase date (a male reached the females in quarantine)."""
    if not batch_ids:
        return set()
    broken: set[int] = set()
    for batch_id, sampled_on, gestation, purchased in (
        await db.execute(
            select(
                Animal.purchase_batch_id,
                AnimalTestSample.sampled_on,
                AnimalTestResult.gestation_day,
                Animal.purchase_date,
            )
            .join(
                AnimalTestResult,
                and_(
                    AnimalTestResult.farm_id == AnimalTestSample.farm_id,
                    AnimalTestResult.sample_id == AnimalTestSample.id,
                ),
            )
            .join(
                Animal,
                and_(
                    Animal.farm_id == AnimalTestSample.farm_id,
                    Animal.id == AnimalTestSample.animal_id,
                ),
            )
            .where(
                AnimalTestSample.farm_id == farm_id,
                Animal.purchase_batch_id.in_(list(batch_ids)),
                AnimalTestResult.result == PREGNANT,
                live_sample(),
                live_result(),
            )
        )
    ).all():
        if gestation is None or purchased is None or batch_id is None:
            continue
        if sampled_on - timedelta(days=int(gestation)) >= purchased:
            broken.add(int(batch_id))
    return broken


# ---------------------------------------------------------------------------
# Writing samples
# ---------------------------------------------------------------------------
@dataclass
class ResultInput:
    """One result to record (the schema's fields, validated by the route)."""

    test: str
    result: str
    resulted_on: date | None = None
    fec_method: str | None = None
    multiplication_factor: int | None = None
    eggs_counted: int | None = None
    strongyle_epg: int | None = None
    nematodirus_epg: int | None = None
    trichuris_epg: int | None = None
    moniezia_epg: int | None = None
    amphistome_epg: int | None = None
    fasciola_epg: int | None = None
    opg: int | None = None
    sedimentation_done: bool = False
    scan_route: str | None = None
    gestation_day: int | None = None
    kid_count: int | None = None
    smear_organism: str | None = None
    lab_reference: str | None = None
    note: str | None = None
    # 'Is 35 days right?' answered yes (IR40).
    gestation_confirmed: bool = False


@dataclass
class SampleInput:
    animal_id: int | None
    kind: str
    tests: list[str]
    pot_number: str | None = None
    pool_animal_ids: list[int] = field(default_factory=list)
    stored_frozen: bool = False
    no_sample_reason: str | None = None
    results: list[ResultInput] = field(default_factory=list)
    # A pooled dung sample taken on the drench day: before the drench?
    taken_before_drench: bool | None = None


@dataclass
class GoatScore:
    animal_id: int
    famacha: int | None
    bcs: float | None


@dataclass
class SamplesOutcome:
    samples: list[AnimalTestSample]
    results: list[AnimalTestResult]
    notes: dict[int, str]
    task_closed: bool


@dataclass(frozen=True)
class LateDuty:
    """A sample duty the system closed because the goats it still waited for
    (``goats``) left the shed or the herd: a sample taken by ``until``, the day
    the last of them left, may still be entered on it (IR35)."""

    task: Task
    until: date
    goats: tuple[Animal, ...]


def _closed_by_the_system(task: Task) -> bool:
    """The system, and nobody else, closed this sample duty."""
    if (task.title_key or "") not in SAMPLE_FORM_KEYS:
        return False
    if task.status == TaskStatus.SKIPPED.value:
        return task.skipped_by_id is None
    return (
        task.status == TaskStatus.DONE.value
        and task.completed_by_id is None
        and (task.title_args or {}).get("closure") == ANSWERED_CLOSURE
        and bool(goats_gone(task))
    )


async def late_duties(db: AsyncSession, farm_id: int, tasks: Sequence[Task]) -> dict[int, LateDuty]:
    """Those of these duties the system closed whose goats have all left
    (``LateDuty``), in a fixed number of statements."""
    from .bars import ward_stays

    whose: dict[int, set[int]] = {}
    batches: set[int] = set()
    for task in tasks:
        if not _closed_by_the_system(task):
            continue
        gone = set(goats_gone(task))
        if task.status == TaskStatus.SKIPPED.value:
            gone |= {*_named_goats(task), *([task.animal_id] if task.animal_id is not None else [])}
        whose[task.id] = gone
        if not gone and task.purchase_batch_id is not None:
            # A scheduled step: its goats are the batch's.
            batches.add(task.purchase_batch_id)
    if not whose:
        return {}
    goats = list(
        (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == farm_id,
                    or_(
                        Animal.id.in_(
                            sorted({goat for own in whose.values() for goat in own}) or [0]
                        ),
                        Animal.purchase_batch_id.in_(sorted(batches) or [0]),
                    ),
                )
                .order_by(Animal.id)
            )
        ).scalars()
    )
    stays = await ward_stays(db, farm_id, goats)

    def left_on(goat: Animal, in_the_shed: bool) -> date | None:
        """The day she left the shed (of a herd duty: the herd)."""
        if not in_the_shed:
            return goat.status_date if goat.status != AnimalStatus.ACTIVE.value else None
        ends = [stay.end for stay in stays.get(goat.id, ())]
        return max((end for end in ends if end), default=None) if None not in ends else None

    found: dict[int, LateDuty] = {}
    for task in tasks:
        if task.id not in whose:
            continue
        gone = whose[task.id]
        own = [
            goat
            for goat in goats
            if (goat.id in gone if gone else goat.purchase_batch_id == task.purchase_batch_id)
        ]
        days = [left_on(goat, task.purchase_batch_id is not None) for goat in own]
        left = [day for day in days if day is not None]
        if not left or len(left) != len(days):
            continue
        found[task.id] = LateDuty(task, max(left), tuple(own))
    return found


async def recent_late_duties(db: AsyncSession, farm_id: int, since: date) -> list[LateDuty]:
    """The farm's duties closed because their goats left, on ``since`` or later,
    that still miss a sample of one of them, the latest first. One the evidence
    had stopped asking before is not offered."""
    from .quarantine_counts import COUNT_MOVED_SKIP_REASON
    from .quarantine_settle import NOT_ASKED_SKIP_REASONS

    moved = COUNT_MOVED_SKIP_REASON.partition("{")[0]
    tasks = list(
        (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == farm_id,
                    Task.title_key.in_(sorted(SAMPLE_FORM_KEYS)),
                    or_(
                        and_(
                            Task.status == TaskStatus.SKIPPED.value,
                            Task.skipped_by_id.is_(None),
                            Task.skip_reason.not_in(sorted(NOT_ASKED_SKIP_REASONS)),
                            ~Task.skip_reason.startswith(moved),
                        ),
                        and_(
                            Task.status == TaskStatus.DONE.value,
                            Task.completed_by_id.is_(None),
                            Task.title_args.has_key("gone_ids"),
                        ),
                    ),
                )
                .order_by(Task.id.desc())
                .limit(LATE_DUTIES_LIMIT)
            )
        ).scalars()
    )
    late = await late_duties(db, farm_id, tasks)
    entered = {
        (int(task_id), int(animal_id))
        for task_id, animal_id in (
            await db.execute(
                select(AnimalTestSample.task_id, AnimalTestSample.animal_id).where(
                    AnimalTestSample.farm_id == farm_id,
                    AnimalTestSample.task_id.in_(sorted(late) or [0]),
                    AnimalTestSample.animal_id.is_not(None),
                    live_sample(),
                )
            )
        ).all()
    }
    return [
        duty
        for task in tasks
        if (duty := late.get(task.id)) is not None
        and duty.until >= since
        and any((task.id, goat.id) not in entered for goat in duty.goats)
    ]


async def visit_put_right_on(db: AsyncSession, task: Task) -> date | None:
    """The day of the batch's day-30 visit whose answer was voided and not
    entered again: the scans of that day stand, so its answer is theirs."""
    if task.title_key != VET_VISIT_KEY or task.purchase_batch_id is None:
        return None
    rows = list(
        (
            await db.execute(
                select(QuarantineInspection)
                .where(
                    QuarantineInspection.farm_id == task.farm_id,
                    QuarantineInspection.purchase_batch_id == task.purchase_batch_id,
                    QuarantineInspection.kind == INSPECTION_VET_VISIT,
                )
                .order_by(QuarantineInspection.id)
            )
        ).scalars()
    )
    if not rows or rows[-1].voided_at is None:
        return None
    return rows[-1].inspected_on


async def record_samples(
    db: AsyncSession,
    farm: Farm,
    task: Task,
    user: User,
    *,
    sampled_on: date | None,
    rows: Sequence[SampleInput],
    sexes_apart: bool | None,
    scores: Sequence[GoatScore],
    business_day: date,
) -> SamplesOutcome:
    """Save the samples form of ``task`` (see the module docstring). The
    caller holds the arrival group's goats, the ward and its batch rows, then
    the task (R89), and runs the settle step after. ``sampled_on`` left out:
    today, or for the day-30 visit's answer put right alone, that visit's own
    day."""
    late = task.status != TaskStatus.PENDING.value and bool(await late_duties(db, farm.id, [task]))
    if task.status != TaskStatus.PENDING.value and not late:
        raise SampleConflictError("This duty is not pending")
    key = task.title_key or ""
    if key not in SAMPLE_FORM_KEYS:
        raise SampleInputError("This duty does not take samples")
    if not rows and key != VET_VISIT_KEY:
        raise SampleInputError("The form names no sample")
    if sampled_on is None:
        put_right = await visit_put_right_on(db, task) if not rows else None
        sampled_on = put_right or business_day
    if sampled_on > business_day:
        raise SampleInputError("sampled_on cannot be in the future for this farm")
    batch = await db.get(PurchaseBatch, task.purchase_batch_id) if task.purchase_batch_id else None
    if batch is not None and sampled_on < batch.date:
        raise SampleInputError("A quarantine sample cannot predate the batch's purchase date")
    asks = await step_asks(db, task, max(sampled_on, task.due_date), there_on=sampled_on)
    earlier = await step_samples(db, task)
    remaining = open_asks(asks, earlier)
    if key == VET_VISIT_KEY and sexes_apart is None:
        raise SampleInputError(
            "The vet visit records whether the males were still penned apart (sexes_apart)"
        )
    is_owner = farm.owner_id == user.id
    if any(row.stored_frozen for row in rows) and not is_owner:
        raise SampleForbiddenError(
            "Only the owner keeps a Johne's sample frozen (no lab yet: the release does not wait)"
        )
    used: set[int] = set()
    plans: list[tuple[AnimalTestSample, SampleInput]] = []
    from .quarantine_counts import story_for_batch

    story = (await story_for_batch(db, batch))[0] if batch is not None else None
    unasked: list[int] = []
    for row in rows:
        ask = _match_ask(row, remaining, used, is_owner=is_owner, step_key=key)
        if ask is None:
            unasked.append(row.animal_id or 0)
            continue
        _validate_row(row, ask)
        _check_window(row, ask, sampled_on, story)
        plans.append((_new_sample(farm, task, batch, user, row, sampled_on), row))
    if unasked:
        raise SampleListChangedError(await _tags_of(db, farm.id, unasked))
    # The rows are append-only: a row's note is worked out before it is
    # written, never added to it after (R2 of the repair-5 plan).
    conflicts = await _conflict_notes(db, farm, [sample for sample, _row in plans], sampled_on)
    for sample, _row in plans:
        sample.outcome_note = conflicts.get(sample.animal_id or 0, "")[:500] or None
        if sample.kind != PREGNANCY_SCAN:
            sample.outcome_note = None
        db.add(sample)
    await db.flush()
    results: list[AnimalTestResult] = []
    for sample, row in plans:
        for result_input in row.results:
            results.append(await _insert_result(db, sample, user, result_input, business_day))
    if key == VET_VISIT_KEY and batch is not None and sexes_apart is not None:
        inspection = QuarantineInspection(
            farm_id=farm.id,
            purchase_batch_id=batch.id,
            task_id=task.id,
            kind=INSPECTION_VET_VISIT,
            inspected_on=sampled_on,
            footbath_done=None,
            sexes_apart=sexes_apart,
            recorded_by_id=user.id,
        )
        db.add(inspection)
        await db.flush()
        for score in scores:
            db.add(
                QuarantineGoatCheck(
                    farm_id=farm.id,
                    inspection_id=inspection.id,
                    animal_id=score.animal_id,
                    famacha=score.famacha,
                    bcs=score.bcs,
                )
            )
    saved = [sample for sample, _row in plans]
    # A goat that left since is never waited for.
    waiting = [ask for ask in open_asks(asks, [*earlier, *saved]) if not ask.left]
    closed = not waiting and not late
    if closed:
        task.status = TaskStatus.DONE.value
        task.completed_by_id = user.id
        task.completed_at = utcnow()
        _clear_task_rejection(task)
    await db.flush()
    return SamplesOutcome(
        saved,
        results,
        {sample.id: sample.outcome_note for sample in saved if sample.outcome_note is not None},
        closed,
    )


async def _tags_of(db: AsyncSession, farm_id: int, animal_ids: Sequence[int]) -> list[str]:
    return sorted(
        (
            await db.execute(
                select(Animal.tag_number).where(
                    Animal.farm_id == farm_id, Animal.id.in_(sorted(set(animal_ids)) or [0])
                )
            )
        ).scalars()
    )


def _match_ask(
    row: SampleInput,
    remaining: Sequence[SampleAsk],
    used: set[int],
    *,
    is_owner: bool,
    step_key: str,
) -> SampleAsk | None:
    if row.animal_id is None and row.kind == JOHNES_FAECES:
        return _match_owner_pool(row, remaining, used, is_owner=is_owner, step_key=step_key)
    for index, ask in enumerate(remaining):
        if index in used:
            continue
        if ask.kind != row.kind:
            continue
        if ask.animal_id is None:
            if row.animal_id is not None:
                continue
            used.add(index)
            return ask
        if row.animal_id == ask.animal_id:
            used.add(index)
            return ask
    return None


def _match_owner_pool(
    row: SampleInput,
    remaining: Sequence[SampleAsk],
    used: set[int],
    *,
    is_owner: bool,
    step_key: str,
) -> SampleAsk:
    """IR10: the owner's priced Johne's pool (OD-19 part 2) is taken only on
    the day-1 dung sample, of 2 to 5 distinct goats that are all its open
    Johne's asks; it answers exactly those asks."""
    if step_key != DUNG_SAMPLE_KEY:
        raise SampleInputError(
            "A Johne's pool is taken only on the day-1 dung sample; a retest is goat by goat"
        )
    if not is_owner:
        raise SampleInputError("Only the owner's priced Johne's pool names no goat")
    pool = list(row.pool_animal_ids)
    if len(set(pool)) != len(pool) or not 2 <= len(pool) <= JOHNES_POOL_MAX:
        raise SampleInputError(
            f"A Johne's pool names 2 to {JOHNES_POOL_MAX} different goats of this batch"
        )
    matched: dict[int, int] = {}
    for index, ask in enumerate(remaining):
        if index in used or ask.kind != JOHNES_FAECES or ask.animal_id is None:
            continue
        if ask.animal_id in pool and ask.animal_id not in matched:
            matched[ask.animal_id] = index
    if set(matched) != set(pool):
        raise SampleInputError(
            "A Johne's pool names only goats this duty still asks a Johne's sample of"
        )
    used.update(matched.values())
    return SampleAsk(None, "", JOHNES_FAECES, (TEST_JOHNES_PCR,))


def _validate_row(row: SampleInput, ask: SampleAsk) -> None:
    tests = list(row.tests)
    if row.no_sample_reason is not None:
        if tests or row.results:
            raise SampleInputError("A 'no sample today' row carries no tests or results")
        # What was asked stays on the row: the ask it left unanswered.
        row.tests = ask.default_tests
        if ask.animal_id is None and row.kind == FEC_POOLED:
            pool = list(row.pool_animal_ids)
            if pool and not set(pool) <= set(ask.pool_candidates):
                raise SampleInputError("The pooled sample names goats that are not in this batch")
            if not pool:
                # The batch's pool that was not taken (the row names its goats).
                there = [goat for goat in ask.pool_candidates if goat not in ask.pool_left]
                row.pool_animal_ids = (there or list(ask.pool_candidates))[: ask.pool_size]
        return
    read = [result.test for result in row.results]
    if not tests:
        # What was read was asked; a row with no reading yet, every test asked
        # and the first of the alternatives.
        tests = list(dict.fromkeys([*ask.tests, *read])) if read else ask.default_tests
        row.tests = tests
    if len(set(tests)) != len(tests):
        raise SampleInputError("A test is named twice on one sample")
    if not set(tests) <= ask.allowed:
        raise SampleInputError("The sample names a test this duty does not ask for")
    if not set(ask.tests) <= set(tests):
        raise SampleInputError("The sample leaves out a test this duty asks for")
    # An RBPT already read with its row may stand alone: the case asks the
    # confirmation by itself next. Sent alone to the laboratory, it may not.
    alone = bool(ask.tests) and set(ask.tests) <= set(read)
    if ask.choices and not set(ask.choices) & set(tests) and not alone:
        raise SampleInputError("Name the confirmation test: iELISA or CFT")
    if ask.animal_id is None and row.kind == FEC_POOLED:
        pool = row.pool_animal_ids
        if len(set(pool)) != len(pool) or not set(pool) <= set(ask.pool_candidates):
            raise SampleInputError("The pooled sample names goats that are not in this batch")
        if not ask.pool_size <= len(pool) <= min(FEC_POOL_MAX, len(ask.pool_candidates)):
            raise SampleInputError(
                f"The pooled sample takes dung from {ask.pool_size} goats (every goat if fewer)"
            )
    elif row.animal_id is not None and row.pool_animal_ids:
        raise SampleInputError("A goat's own sample names no pool")
    if row.stored_frozen and row.kind not in (JOHNES_FAECES, SERUM):
        raise SampleInputError("Only a Johne's sample is kept frozen")
    for result in row.results:
        if result.test not in tests:
            raise SampleInputError("A result names a test the sample was not sent for")


def _check_window(row: SampleInput, ask: SampleAsk, sampled_on: date, story: Any) -> None:
    """IR5: a row sampled before its ask's floor is refused (a 'no sample
    today' row too); a worm count's floor is her own (L(s) + 14, the count
    story); a real pooled baseline after its window is refused."""
    tag = ask.tag
    if row.kind == FEC and ask.animal_id is not None:
        own = story.goats.get(ask.animal_id) if story is not None else None
        floor = own.floor_on(sampled_on) if own is not None else None
        if floor is None or sampled_on < floor:
            raise SampleNotDueError(tag, floor)
        return
    if ask.not_before is not None and sampled_on < ask.not_before:
        raise SampleNotDueError(tag or "the batch", ask.not_before)
    if row.kind != FEC_POOLED or row.no_sample_reason is not None:
        row.taken_before_drench = None
        return
    if ask.not_after is not None and sampled_on > ask.not_after + timedelta(days=1):
        raise SampleTooLateError(ask.not_after)
    if ask.drench_on is None or sampled_on < ask.drench_on:
        row.taken_before_drench = None
    elif row.taken_before_drench is None:
        # On the drench day itself: asked, never guessed.
        raise PoolBeforeDrenchError()


def _new_sample(
    farm: Farm,
    task: Task,
    batch: PurchaseBatch | None,
    user: User,
    row: SampleInput,
    sampled_on: date,
) -> AnimalTestSample:
    return AnimalTestSample(
        farm_id=farm.id,
        animal_id=row.animal_id,
        purchase_batch_id=batch.id if batch is not None else None,
        task_id=task.id,
        kind=row.kind,
        sampled_on=sampled_on,
        pot_number=(row.pot_number or "").strip() or None,
        pool_animal_ids=sorted(set(row.pool_animal_ids)),
        tests_requested=list(row.tests),
        stored_frozen=row.stored_frozen,
        before_drench=row.taken_before_drench,
        no_sample_reason=(row.no_sample_reason or "").strip() or None,
        recorded_by_id=user.id,
    )


async def _conflict_notes(
    db: AsyncSession, farm: Farm, samples: Sequence[AnimalTestSample], on: date
) -> dict[int, str]:
    """{doe: the note} of every scan row (taken ``on`` that day) for a doe whose
    records already said she kidded or lost a pregnancy since her purchase: it
    is saved with the note, never refused (design 11). A scan typed after a
    kidding it was taken before conflicts with nothing."""
    does = sorted(
        {
            sample.animal_id
            for sample in samples
            if sample.kind == PREGNANCY_SCAN and sample.animal_id is not None
        }
    )
    if not does:
        return {}
    kidded = select(KiddingRecord.doe_id).join(Animal, Animal.id == KiddingRecord.doe_id)
    lost = select(BreedingRecord.doe_id).join(Animal, Animal.id == BreedingRecord.doe_id)
    ended = union(
        kidded.where(
            KiddingRecord.farm_id == farm.id,
            KiddingRecord.doe_id.in_(does),
            KiddingRecord.date.between(Animal.purchase_date, on),
        ),
        lost.where(
            BreedingRecord.farm_id == farm.id,
            BreedingRecord.doe_id.in_(does),
            BreedingRecord.outcome == BreedingOutcome.ABORTED.value,
            BreedingRecord.loss_date.between(Animal.purchase_date, on),
        ),
    )
    note = (
        "Saved, but her records show a kidding or a pregnancy loss since her purchase: "
        "the vet checks her records"
    )
    return {int(doe_id): note for doe_id in (await db.execute(ended)).scalars()}


# ---------------------------------------------------------------------------
# Writing results
# ---------------------------------------------------------------------------
def _validate_result(sample: AnimalTestSample, data: ResultInput, business_day: date) -> date:
    if sample.no_sample_reason is not None:
        raise SampleInputError("A 'no sample today' row takes no result")
    if data.test not in TESTS_BY_KIND.get(sample.kind, ()):
        raise SampleInputError("This sample cannot carry that test")
    if data.test not in (sample.tests_requested or []):
        raise SampleInputError("The sample was not sent for that test")
    resulted_on = data.resulted_on or business_day
    if resulted_on > business_day:
        raise SampleInputError("resulted_on cannot be in the future for this farm")
    if resulted_on < sample.sampled_on:
        raise SampleInputError("A result cannot predate its sample")
    if data.test == TEST_FEC:
        if data.result != SAMPLE_FAILED:
            if data.fec_method is None:
                raise SampleInputError("A worm count needs its method (R17)")
            if data.multiplication_factor is None or data.eggs_counted is None:
                raise SampleInputError(
                    "A worm count needs the eggs counted and the method's factor"
                )
            if data.strongyle_epg is None:
                raise SampleInputError("A worm count needs the strongyle-type eggs per gram")
            expected = POSITIVE if data.strongyle_epg > 0 else NEGATIVE
            if data.result != expected:
                raise SampleInputError(
                    "A worm count is POSITIVE exactly when strongyle-type eggs were found"
                )
        if (data.amphistome_epg is not None or data.fasciola_epg is not None) and not (
            data.sedimentation_done
        ):
            raise SampleInputError("Fluke and amphistome eggs are counted by sedimentation")
    elif (
        any(
            value is not None
            for value in (
                data.fec_method,
                data.multiplication_factor,
                data.eggs_counted,
                data.strongyle_epg,
                data.nematodirus_epg,
                data.trichuris_epg,
                data.moniezia_epg,
                data.amphistome_epg,
                data.fasciola_epg,
                data.opg,
            )
        )
        or data.sedimentation_done
    ):
        raise SampleInputError("Egg counts belong to a worm count only")
    if data.test == TEST_PREGNANCY_SCAN:
        if data.result not in (PREGNANT, OPEN, NOT_SURE):
            raise SampleInputError("A scan is PREGNANT, OPEN or NOT_SURE")
        if data.result != NOT_SURE and data.scan_route is None:
            raise SampleInputError("Say whether the scan was through the rectum or the belly")
        if data.result == PREGNANT and data.gestation_day is None:
            raise SampleInputError("A pregnant scan says how far on she is (gestation day)")
    elif (
        data.scan_route is not None or data.gestation_day is not None or data.kid_count is not None
    ):
        raise SampleInputError("Scan fields belong to a pregnancy scan only")
    if data.result != PREGNANT and (data.gestation_day is not None or data.kid_count is not None):
        raise SampleInputError("Gestation and kid count belong to a pregnant scan")
    if data.test not in (TEST_PREGNANCY_SCAN,) and data.result in (PREGNANT, OPEN, NOT_SURE):
        raise SampleInputError("That result belongs to a pregnancy scan")
    if data.test == TEST_FEC and data.result == INCONCLUSIVE:
        raise SampleInputError("A worm count is never inconclusive: positive, negative or spoiled")
    if data.smear_organism is not None and (
        data.test != TEST_BLOOD_SMEAR
        or data.result != POSITIVE
        or data.smear_organism not in SMEAR_ORGANISMS
    ):
        raise SampleInputError("The organism belongs to a positive blood smear")
    return resulted_on


async def _insert_result(
    db: AsyncSession,
    sample: AnimalTestSample,
    user: User,
    data: ResultInput,
    business_day: date,
) -> AnimalTestResult:
    resulted_on = _validate_result(sample, data, business_day)
    live = (
        await db.execute(
            select(AnimalTestResult.id).where(
                AnimalTestResult.farm_id == sample.farm_id,
                AnimalTestResult.sample_id == sample.id,
                AnimalTestResult.test == data.test,
                live_result(),
            )
        )
    ).scalar_one_or_none()
    if live is not None:
        raise SampleConflictError(
            "This sample already has a live result for that test: void it to correct it"
        )
    fec = data.test == TEST_FEC
    result = AnimalTestResult(
        farm_id=sample.farm_id,
        sample_id=sample.id,
        test=data.test,
        result=data.result,
        resulted_on=resulted_on,
        fec_method=data.fec_method if fec else None,
        multiplication_factor=data.multiplication_factor if fec else None,
        eggs_counted=data.eggs_counted if fec else None,
        strongyle_epg=data.strongyle_epg if fec else None,
        nematodirus_epg=data.nematodirus_epg if fec else None,
        trichuris_epg=data.trichuris_epg if fec else None,
        moniezia_epg=data.moniezia_epg if fec else None,
        amphistome_epg=data.amphistome_epg if fec else None,
        fasciola_epg=data.fasciola_epg if fec else None,
        opg=data.opg if fec else None,
        sedimentation_done=bool(data.sedimentation_done) if fec else False,
        scan_route=data.scan_route,
        gestation_day=data.gestation_day,
        kid_count=data.kid_count,
        gestation_confirmed=data.result == PREGNANT and data.gestation_confirmed,
        smear_organism=data.smear_organism,
        lab_reference=(data.lab_reference or "").strip() or None,
        note=(data.note or "").strip() or None,
        recorded_by_id=user.id,
    )
    db.add(result)
    await db.flush()
    return result


async def record_results(
    db: AsyncSession,
    sample: AnimalTestSample,
    user: User,
    rows: Sequence[ResultInput],
    *,
    business_day: date,
) -> list[AnimalTestResult]:
    """Enter results on a live sample (the caller runs the settle step after)."""
    if sample.voided_at is not None:
        raise SampleConflictError("This sample was voided")
    if len({row.test for row in rows}) != len(rows):
        raise SampleInputError("A test is named twice")
    return [await _insert_result(db, sample, user, row, business_day) for row in rows]


def herd_kind_label(kind: str) -> str:
    """The sample's English word in a herd duty's title."""
    return {
        SERUM: "blood",
        JOHNES_FAECES: "dung",
        FEC: "dung",
        BLOOD_SMEAR: "blood smear",
        SKIN_SCRAPING: "skin scraping",
        PREGNANCY_SCAN: "scan",
    }.get(kind, "sample")


def handling_days(batch: PurchaseBatch) -> list[date]:
    """The batch's handling days (11, 18, 25, 30, 32, 39, 53, then every 7)."""
    days = list(QUARANTINE_HANDLING_DAYS)
    nxt = days[-1] + QUARANTINE_LATER_HANDLING_DAYS
    while nxt <= _HANDLING_WALK_LIMIT_DAY:
        days.append(nxt)
        nxt += QUARANTINE_LATER_HANDLING_DAYS
    return [quarantine_step_due(batch, day) for day in days]


def _flock(value: str | None) -> str | None:
    """A source flock's name, normalized (trimmed, lower case, single spaces)."""
    return " ".join(value.split()).lower() or None if value else None


async def same_flock_goats(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int]
) -> dict[int, list[str]]:
    """R45 (3), R65 (1): for each of these goats, the ear tags of the other
    bought goats on the farm from her source flock (her own, else her batch's
    supplier)."""
    if not animal_ids:
        return {}
    flocks: dict[int, str | None] = {}
    others: dict[str, list[tuple[int, str]]] = {}
    for goat_id, tag, status, own, supplier in (
        await db.execute(
            select(
                Animal.id,
                Animal.tag_number,
                Animal.status,
                Animal.source_flock,
                PurchaseBatch.supplier,
            )
            .join(
                PurchaseBatch,
                and_(
                    PurchaseBatch.farm_id == Animal.farm_id,
                    PurchaseBatch.id == Animal.purchase_batch_id,
                ),
            )
            .where(
                Animal.farm_id == farm_id,
                or_(
                    Animal.status == AnimalStatus.ACTIVE.value,
                    Animal.id.in_(list(animal_ids)),
                ),
            )
            .order_by(Animal.id)
        )
    ).all():
        flock = _flock(own) or _flock(supplier)
        flocks[int(goat_id)] = flock
        if flock is not None and status == AnimalStatus.ACTIVE.value:
            others.setdefault(flock, []).append((int(goat_id), str(tag)[:50]))
    return {
        goat_id: [tag for other, tag in others.get(flock, []) if other != goat_id]
        for goat_id in animal_ids
        if (flock := flocks.get(goat_id)) is not None
    }


# ---------------------------------------------------------------------------
# Voids
# ---------------------------------------------------------------------------
def may_void_result(result: AnimalTestResult, *, farm: Farm, user: User, today_: date) -> bool:
    """The owner, or whoever entered the result on the same farm day."""
    if farm.owner_id == user.id:
        return True
    return (
        result.recorded_by_id == user.id
        and business_date(result.recorded_at, farm.timezone) == today_
    )


def may_void_sample(sample: AnimalTestSample, *, farm: Farm, user: User, today_: date) -> bool:
    """The owner, or whoever recorded the sample on the same farm day (the
    void route and LabSampleOut.can_void read this one rule)."""
    if farm.owner_id == user.id:
        return True
    return (
        sample.recorded_by_id == user.id
        and business_date(sample.recorded_at, farm.timezone) == today_
    )


async def void_result(db: AsyncSession, result: AnimalTestResult, user: User, reason: str) -> None:
    """Void one live result (a correction). The settle step the caller runs
    after takes back what it alone asked for."""
    if result.voided_at is not None:
        raise SampleConflictError("This result is already voided")
    result.voided_at = utcnow()
    result.voided_by_id = user.id
    result.void_reason = reason
    await db.flush()


async def void_sample(db: AsyncSession, sample: AnimalTestSample, user: User, reason: str) -> None:
    """Void a sample with no live result (recorded for the wrong goat, D8), or
    a 'no sample today' row ticked by mistake: the ask it answered stands
    again, on its own duty while that is open, else by the settle step."""
    if sample.voided_at is not None:
        raise SampleConflictError("This sample is already voided")
    live = (
        await db.execute(
            select(AnimalTestResult.id).where(
                AnimalTestResult.farm_id == sample.farm_id,
                AnimalTestResult.sample_id == sample.id,
                live_result(),
            )
        )
    ).first()
    if live is not None:
        raise SampleConflictError("Void the sample's results first")
    sample.voided_at = utcnow()
    sample.voided_by_id = user.id
    sample.void_reason = reason
    await db.flush()


async def waiting_samples(db: AsyncSession, farm_id: int) -> list[AnimalTestSample]:
    """Every live sample of the farm with a test it asked still unread (IR38),
    oldest first, whatever became of its duty, goat or batch."""
    unread = [
        and_(
            AnimalTestSample.tests_requested.contains([test]),
            ~select(AnimalTestResult.id)
            .where(
                AnimalTestResult.farm_id == AnimalTestSample.farm_id,
                AnimalTestResult.sample_id == AnimalTestSample.id,
                AnimalTestResult.test == test,
                live_result(),
            )
            .correlate(AnimalTestSample)
            .exists(),
        )
        for test in sorted({test for tests in TESTS_BY_KIND.values() for test in tests})
    ]
    return list(
        (
            await db.execute(
                select(AnimalTestSample)
                .where(
                    AnimalTestSample.farm_id == farm_id,
                    AnimalTestSample.no_sample_reason.is_(None),
                    live_sample(),
                    or_(*unread),
                )
                .order_by(AnimalTestSample.sampled_on, AnimalTestSample.id)
                .limit(WAITING_SAMPLES_LIMIT)
            )
        ).scalars()
    )


def goats_of(samples: Sequence[AnimalTestSample]) -> list[int]:
    """Every goat these samples name (a pool's members too)."""
    found = {sample.animal_id for sample in samples if sample.animal_id is not None}
    for sample in samples:
        found |= {int(item) for item in sample.pool_animal_ids or []}
    return sorted(found)


__all__ = [
    "BRUCELLOSIS_RETEST_MIN_DAYS",
    "BRUCELLOSIS_TEST_MIN_AGE_MONTHS",
    "CONFIRMATION_ASK_KEYS",
    "MANGE_MAX_TREATMENTS",
    "POST_DRENCH_COUNT_DAYS",
    "SAMPLE_FORM_KEYS",
    "SAMPLE_STEP_KEYS",
    "SCHEDULED_SAMPLE_KEYS",
    "TREATMENT_STEP_SUBSTANCES",
    "WARD_TREATMENT_KEYS",
    "GoatScore",
    "LateDuty",
    "PoolBeforeDrenchError",
    "ResultInput",
    "SampleAsk",
    "SampleConflictError",
    "SampleForbiddenError",
    "SampleInput",
    "SampleInputError",
    "SampleListChangedError",
    "SampleNotDueError",
    "SampleTooLateError",
    "SamplesOutcome",
    "asks_not_due",
    "certifying_open_scans",
    "goat_asks",
    "goats_of",
    "in_brucellosis_cohort",
    "in_scan_list",
    "late_duties",
    "may_void_result",
    "may_void_sample",
    "open_asks",
    "pending_result_goats",
    "pool_window_end",
    "recent_late_duties",
    "record_results",
    "record_samples",
    "same_flock_goats",
    "step_asks",
    "step_samples",
    "task_ask_key",
    "visit_put_right_on",
    "void_result",
    "void_sample",
    "waiting_samples",
]
