"""The one exit rule: may this goat leave the shed, leave the farm alive, or be
bred? (quarantine-v2 round B, repair 5; design 7, IR30, IR42)

======================  ====================================================
code                    meaning
======================  ====================================================
a bar's own reason      a live breeding bar (services/bars)
INVESTIGATION_OPEN      her own brucellosis case is open
BRUCELLOSIS_PENDING     her blood is at the laboratory, or a test is asked of
                        her because of a finding, a case, a shed mate or a
                        failed sample (the ROUTINE first test of a bought goat
                        blocks no sale; her blood at the laboratory does)
GROUP_BRUCELLOSIS       she shared the shed with a goat whose brucellosis is
                        open, confirmed or unread
JOHNES_PENDING          a Johne's result at the laboratory (one kept frozen
                        never waits), or a retest asked
SIRE_RBPT_REQUIRED      a goat of a purchase batch, male or female, with no
                        negative brucellosis test since her purchase (DAHD
                        SVTG 3.16: 'the breeding stock including breeding
                        males')
======================  ====================================================

Exposure is judged by the days two goats shared the shed, never by the
purchase date (``shed_exposure``). Every path that releases, sells, culls,
breeds or suggests a goat reads this module: the per-goat answers are read
with the same SQL clauses the candidate and suggestion lists filter with, so
the two cannot disagree.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from sqlalchemy import Integer, and_, case, cast, exists, false, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    Animal,
    AnimalBreedingBar,
    AnimalStatus,
    AnimalTestResult,
    AnimalTestSample,
    BrucellosisInvestigation,
    Bucket,
    BucketMove,
    PurchaseBatch,
    Task,
    TaskStatus,
)
from ..models.quarantine_results import (
    CONFIRMATION_TESTS,
    INVESTIGATION_OPEN,
    NEGATIVE,
    POSITIVE,
    SAMPLE_FAILED,
    TEST_JOHNES_ELISA,
    TEST_JOHNES_PCR,
    TEST_RBPT,
)
from .bars import (
    brucellosis_negative_clause,
    last_shared_day,
    open_investigation_clause,
    slaughter_only_clause,
    ward_stays,
)
from .brucellosis_case import CLOSED_POSITIVE, LEFT_HERD
from .test_results import (
    BRUCELLOSIS_RETEST_MIN_DAYS,
    BRUCELLOSIS_TESTS,
    CONFIRM_KEY,
    HERD_TEST_SAMPLE_KEY,
    JOHNES_RETEST_KEY,
    JOHNES_TESTS,
    RBPT_KEY,
    RECONFIRM_KEY,
    RESAMPLE_KEY,
    RETEST_KEY,
    in_brucellosis_cohort,
    live_result,
    live_sample,
)

INVESTIGATION_OPEN_CODE = "INVESTIGATION_OPEN"
BRUCELLOSIS_PENDING = "BRUCELLOSIS_PENDING"
GROUP_BRUCELLOSIS = "GROUP_BRUCELLOSIS"
JOHNES_PENDING = "JOHNES_PENDING"
SIRE_RBPT_REQUIRED = "SIRE_RBPT_REQUIRED"
# The refusals that wait for a test, after the pen-move and quarantine guards.
MISSING_TEST_CODES: tuple[str, ...] = (
    BRUCELLOSIS_PENDING,
    GROUP_BRUCELLOSIS,
    JOHNES_PENDING,
    SIRE_RBPT_REQUIRED,
)
# How an exit to a licensed slaughterhouse is kept on the goat (status_notes),
# before anything else the person wrote.
SLAUGHTERHOUSE_NOTE = "Licensed slaughterhouse"
# What to do instead, in the words of every refusal to breed.
BREEDING_WORDS: Mapping[str, str] = {
    INVESTIGATION_OPEN_CODE: "her brucellosis tests are not finished",
    BRUCELLOSIS_PENDING: "her brucellosis blood test is not finished: wait for its result",
    GROUP_BRUCELLOSIS: "she shared the quarantine shed with a goat whose brucellosis test is open "
    "or positive: she is bred after that goat is cleared, or after her own blood test 30 days "
    "later is negative",
    JOHNES_PENDING: "her Johne's test is not finished: wait for its result",
    SIRE_RBPT_REQUIRED: "a bought goat is bred only after a negative brucellosis blood test "
    "(RBPT): take the blood first (for a male, 'Keep for breeding' on his page asks the test); a "
    "mating that already happened is entered afterwards with its real date",
}


def breeding_refused_text(tag: str, code: str) -> str:
    """The refusal of a service or a joining: which goat, why, and what to do
    instead."""
    words = BREEDING_WORDS.get(code)
    return f"{tag} is barred from breeding ({code})" + (f": {words}" if words else "")


# ---------------------------------------------------------------------------
# The clauses (correlated to Animal)
# ---------------------------------------------------------------------------
def _unread(tests: Collection[str]) -> ColumnElement[bool]:
    """The sample asked one of these tests and has no live result for it."""
    return or_(
        *(
            and_(
                AnimalTestSample.tests_requested.contains([test]),
                ~exists()
                .where(
                    AnimalTestResult.farm_id == AnimalTestSample.farm_id,
                    AnimalTestResult.sample_id == AnimalTestSample.id,
                    AnimalTestResult.test == test,
                    live_result(),
                )
                .correlate(AnimalTestSample),
            )
            for test in sorted(tests)
        )
    )


def _at_the_lab(farm_id: Any, animal_id: Any, tests: Collection[str]) -> ColumnElement[bool]:
    return exists().where(
        AnimalTestSample.farm_id == farm_id,
        AnimalTestSample.animal_id == animal_id,
        AnimalTestSample.no_sample_reason.is_(None),
        AnimalTestSample.stored_frozen.is_(False),
        live_sample(),
        _unread(tests),
    )


def _named_by_a_duty(
    farm_id: Any, animal_id: Any, where: ColumnElement[bool], *, due_by: date | None
) -> ColumnElement[bool]:
    """A PENDING duty that is hers, or names her, fits ``where`` (``due_by``:
    only one due by that day)."""
    pending = [
        Task.farm_id == farm_id,
        Task.status == TaskStatus.PENDING.value,
        where,
        *([Task.due_date <= due_by] if due_by is not None else []),
    ]
    named = (
        select(cast(func.jsonb_array_elements_text(Task.title_args["animal_ids"]), Integer))
        .where(*pending, Task.animal_id.is_(None), Task.purchase_batch_id.is_not(None))
        .correlate(Animal)
    )
    return or_(exists().where(*pending, Task.animal_id == animal_id), animal_id.in_(named))


def _asks(tests: Collection[str], keys: Collection[str]) -> ColumnElement[bool]:
    """A duty of ``keys`` (a step, or its herd twin), or a 'sample again' for
    one of ``tests``."""
    ask_key = case(
        (Task.title_key == HERD_TEST_SAMPLE_KEY, Task.title_args["ask_key"].astext),
        else_=Task.title_key,
    )
    again = or_(*(Task.title_args["tests"].contains([test]) for test in sorted(tests)))
    return or_(ask_key.in_(sorted(keys)), and_(ask_key == RESAMPLE_KEY, again))


def brucellosis_pending_clause(
    farm_id: Any, animal_id: Any, *, due_by: date | None = None
) -> ColumnElement[bool]:
    """BRUCELLOSIS_PENDING (see the module docstring)."""
    routine = and_(
        or_(
            Task.title_key == RBPT_KEY,
            and_(
                Task.title_key == HERD_TEST_SAMPLE_KEY,
                Task.title_args["ask_key"].astext == RBPT_KEY,
            ),
        ),
        ~Task.title_args.has_key("investigation_id"),
    )
    asked = and_(
        _asks(BRUCELLOSIS_TESTS, (RBPT_KEY, CONFIRM_KEY, RECONFIRM_KEY, RETEST_KEY)),
        func.coalesce(~routine, true()),
    )
    return or_(
        _at_the_lab(farm_id, animal_id, BRUCELLOSIS_TESTS),
        _named_by_a_duty(farm_id, animal_id, asked, due_by=due_by),
    )


def _johnes_unconfirmed(farm_id: Any, animal_id: Any) -> ColumnElement[bool]:
    """Her Johne's ELISA is positive and no PCR of her own is read."""

    def own(test: str, outcomes: Sequence[str]) -> ColumnElement[bool]:
        return (
            select(AnimalTestResult.id)
            .join(
                AnimalTestSample,
                and_(
                    AnimalTestSample.farm_id == AnimalTestResult.farm_id,
                    AnimalTestSample.id == AnimalTestResult.sample_id,
                ),
            )
            .where(
                AnimalTestResult.farm_id == farm_id,
                AnimalTestSample.animal_id == animal_id,
                AnimalTestResult.test == test,
                AnimalTestResult.result.in_(list(outcomes)),
                live_result(),
                live_sample(),
            )
            .correlate(Animal)
            .exists()
        )

    return and_(
        own(TEST_JOHNES_ELISA, (POSITIVE,)),
        ~own(TEST_JOHNES_PCR, (POSITIVE, NEGATIVE)),
    )


def johnes_pending_clause(
    farm_id: Any, animal_id: Any, *, due_by: date | None = None
) -> ColumnElement[bool]:
    """JOHNES_PENDING: a Johne's test of her own sample or of an owner's pool
    that names her at the laboratory, or asked again of her. A sample kept
    frozen never waits, except for a goat whose ELISA is positive with no PCR of
    hers read (only the PCR decides)."""
    pooled = exists().where(
        AnimalTestSample.farm_id == farm_id,
        AnimalTestSample.animal_id.is_(None),
        AnimalTestSample.pool_animal_ids.contains(func.to_jsonb(animal_id)),
        AnimalTestSample.no_sample_reason.is_(None),
        AnimalTestSample.stored_frozen.is_(False),
        live_sample(),
        _unread(JOHNES_TESTS),
    )
    frozen = and_(
        exists().where(
            AnimalTestSample.farm_id == farm_id,
            AnimalTestSample.animal_id == animal_id,
            AnimalTestSample.no_sample_reason.is_(None),
            AnimalTestSample.stored_frozen.is_(True),
            live_sample(),
            _unread((TEST_JOHNES_PCR,)),
        ),
        _johnes_unconfirmed(farm_id, animal_id),
    )
    return or_(
        _at_the_lab(farm_id, animal_id, JOHNES_TESTS),
        pooled,
        frozen,
        _named_by_a_duty(
            farm_id, animal_id, _asks(JOHNES_TESTS, (JOHNES_RETEST_KEY,)), due_by=due_by
        ),
    )


def untested_clause() -> ColumnElement[bool]:
    """SIRE_RBPT_REQUIRED (R44, widened to does: DAHD SVTG 3.16)."""
    return and_(
        Animal.purchase_batch_id.is_not(None),
        ~brucellosis_negative_clause(
            Animal.farm_id, Animal.id, func.coalesce(Animal.purchase_date, date.min)
        ),
    )


def _first_bar(animal_id: Any) -> Any:
    """Her oldest live bar's reason."""
    return (
        select(AnimalBreedingBar.reason)
        .where(AnimalBreedingBar.animal_id == animal_id, AnimalBreedingBar.voided_at.is_(None))
        .order_by(AnimalBreedingBar.id)
        .limit(1)
        .correlate(Animal)
        .scalar_subquery()
    )


def _breeding_checks(
    exposed: Collection[int], *, bars_only: bool
) -> list[tuple[str, ColumnElement[bool]]]:
    """Each code of a refusal to breed with its clause, in the order they
    answer: her own case first, then the tests still missing."""
    checks: list[tuple[str, ColumnElement[bool]]] = [
        (INVESTIGATION_OPEN_CODE, open_investigation_clause(Animal.id))
    ]
    if bars_only:
        return checks
    return [
        *checks,
        (BRUCELLOSIS_PENDING, brucellosis_pending_clause(Animal.farm_id, Animal.id)),
        (GROUP_BRUCELLOSIS, Animal.id.in_(sorted(exposed)) if exposed else false()),
        (JOHNES_PENDING, johnes_pending_clause(Animal.farm_id, Animal.id)),
        (SIRE_RBPT_REQUIRED, untested_clause()),
    ]


def may_breed_clause(exposed: Collection[int]) -> ColumnElement[bool]:
    """SQL: nothing refuses her for breeding (``exposed``: the farm's
    ``shed_exposure`` for breeding)."""
    return and_(
        _first_bar(Animal.id).is_(None),
        *(~clause for _code, clause in _breeding_checks(exposed, bars_only=False)),
    )


def live_sale_refused_clause(animal_id: Any, farm_id: Any) -> ColumnElement[bool]:
    """SQL: a goat of the herd pens the app refuses every live sale: a
    slaughter-only bar, an open case, or a disease test not finished."""
    return or_(
        slaughter_only_clause(animal_id),
        open_investigation_clause(animal_id),
        brucellosis_pending_clause(farm_id, animal_id),
        johnes_pending_clause(farm_id, animal_id),
    )


# ---------------------------------------------------------------------------
# Who shared the shed with whom
# ---------------------------------------------------------------------------
async def _brucellosis_sources(
    db: AsyncSession, farm_id: int
) -> tuple[dict[int, set[str]], set[int]]:
    """(each goat's open, confirmed or left-open cases; the goats with
    brucellosis blood at the laboratory). A case with no result or finding
    behind it (none the app writes) holds its own goat, never her mates."""
    cases: dict[int, set[str]] = defaultdict(set)
    for animal_id, status in (
        await db.execute(
            select(BrucellosisInvestigation.animal_id, BrucellosisInvestigation.status).where(
                BrucellosisInvestigation.farm_id == farm_id,
                BrucellosisInvestigation.voided_at.is_(None),
                BrucellosisInvestigation.status.in_(
                    [INVESTIGATION_OPEN, CLOSED_POSITIVE, LEFT_HERD]
                ),
                or_(
                    BrucellosisInvestigation.source_result_id.is_not(None),
                    BrucellosisInvestigation.source_finding_id.is_not(None),
                ),
            )
        )
    ).all():
        cases[int(animal_id)].add(str(status))
    unread = {
        int(animal_id)
        for animal_id in (
            await db.execute(
                select(AnimalTestSample.animal_id).where(
                    AnimalTestSample.farm_id == farm_id,
                    AnimalTestSample.animal_id.is_not(None),
                    AnimalTestSample.no_sample_reason.is_(None),
                    live_sample(),
                    _unread(BRUCELLOSIS_TESTS),
                )
            )
        ).scalars()
        if animal_id is not None
    }
    return cases, unread


async def _own_negatives(
    db: AsyncSession, farm_id: int, animal_ids: Collection[int], since: date
) -> dict[int, list[date]]:
    """The days these goats gave a serum that was brucellosis negative: an RBPT
    NEGATIVE, or every readable confirmation NEGATIVE."""
    read: dict[tuple[int, int, date], list[tuple[str, str]]] = defaultdict(list)
    for animal_id, sample_id, on, test, outcome in (
        await db.execute(
            select(
                AnimalTestSample.animal_id,
                AnimalTestSample.id,
                AnimalTestSample.sampled_on,
                AnimalTestResult.test,
                AnimalTestResult.result,
            )
            .join(
                AnimalTestResult,
                and_(
                    AnimalTestResult.farm_id == AnimalTestSample.farm_id,
                    AnimalTestResult.sample_id == AnimalTestSample.id,
                ),
            )
            .where(
                AnimalTestSample.farm_id == farm_id,
                AnimalTestSample.animal_id.in_(sorted(animal_ids) or [0]),
                AnimalTestSample.sampled_on >= since,
                AnimalTestResult.test.in_(sorted(BRUCELLOSIS_TESTS)),
                AnimalTestResult.result != SAMPLE_FAILED,
                live_sample(),
                live_result(),
            )
        )
    ).all():
        read[(int(animal_id), int(sample_id), on)].append((str(test), str(outcome)))
    found: dict[int, list[date]] = defaultdict(list)
    for (animal_id, _sample_id, on), results in read.items():
        confirmed = [outcome for test, outcome in results if test in CONFIRMATION_TESTS]
        screened = [outcome for test, outcome in results if test == TEST_RBPT]
        if all(outcome == NEGATIVE for outcome in confirmed or screened):
            found[animal_id].append(on)
    return found


async def shed_exposure(
    db: AsyncSession,
    farm_id: int,
    animals: Sequence[Animal] | None = None,
    *,
    leaving_on: date | None = None,
) -> dict[int, list[str]]:
    """{goat: the ear tags of the goats she waits for} (GROUP_BRUCELLOSIS), of
    ``animals`` or of every goat that ever was in the shed.

    To be bred (``leaving_on`` None): she shared the shed with a goat whose
    case is open, was open when she left the herd, or is confirmed, or whose
    brucellosis blood is unread, until that goat is cleared or her own negative
    30 or more days after the last shared day. To leave the shed
    (``leaving_on``): only a goat of the brucellosis cohort (R40: the meat
    males and the kids are free), while such a goat is in the shed, or has left
    it with her blood unread."""
    cases, unread = await _brucellosis_sources(db, farm_id)
    wanted = set(cases) | unread
    if not wanted:
        return {}
    sources = {
        goat.id: goat
        for goat in (
            await db.execute(
                select(Animal).where(Animal.farm_id == farm_id, Animal.id.in_(sorted(wanted)))
            )
        ).scalars()
    }
    stays = await ward_stays(db, farm_id, list(sources.values()))
    spells = [stay for own in stays.values() for stay in own]
    if not spells:
        return {}
    if animals is None:
        last = max((stay.end or date.max for stay in spells), default=date.min)
        shed = Bucket.QUARANTINE.value
        was_there = exists().where(
            BucketMove.farm_id == farm_id,
            BucketMove.animal_id == Animal.id,
            or_(BucketMove.from_bucket == shed, BucketMove.to_bucket == shed),
        )
        animals = list(
            (
                await db.execute(
                    select(Animal)
                    .where(
                        Animal.farm_id == farm_id,
                        or_(
                            Animal.purchase_batch_id.is_not(None),
                            Animal.current_bucket == shed,
                            was_there,
                        ),
                        func.coalesce(Animal.purchase_date, Animal.date_of_birth, date.min) <= last,
                    )
                    .order_by(Animal.id)
                )
            ).scalars()
        )
    stays |= await ward_stays(db, farm_id, [goat for goat in animals if goat.id not in stays])
    met: dict[int, list[tuple[int, date | None]]] = defaultdict(list)
    for goat in animals:
        for source_id in sources:
            if source_id == goat.id:
                continue
            together, last_day = last_shared_day(stays.get(goat.id, ()), stays.get(source_id, ()))
            if together or last_day is not None:
                met[goat.id].append((source_id, last_day))
    if not met:
        return {}
    if leaving_on is not None:
        return await _held_in_the_shed(
            db, farm_id, animals, met, sources, cases, unread, leaving_on
        )
    gap = timedelta(days=BRUCELLOSIS_RETEST_MIN_DAYS)
    first = min((day for own in met.values() for _source, day in own if day), default=date.max)
    negatives = (
        await _own_negatives(db, farm_id, list(met), first + gap) if first != date.max else {}
    )
    found: dict[int, list[str]] = {}
    for goat_id, own in met.items():
        held = [
            sources[source_id].tag_number
            for source_id, day in own
            if day is None or not any(on >= day + gap for on in negatives.get(goat_id, ()))
        ]
        if held:
            found[goat_id] = sorted(held)
    return found


async def _held_in_the_shed(
    db: AsyncSession,
    farm_id: int,
    animals: Sequence[Animal],
    met: Mapping[int, Sequence[tuple[int, date | None]]],
    sources: Mapping[int, Animal],
    cases: Mapping[int, Collection[str]],
    unread: Collection[int],
    on: date,
) -> dict[int, list[str]]:
    batches = {
        batch.id: batch
        for batch in (
            await db.execute(
                select(PurchaseBatch).where(
                    PurchaseBatch.farm_id == farm_id,
                    PurchaseBatch.id.in_({goat.purchase_batch_id or 0 for goat in animals}),
                )
            )
        ).scalars()
    }

    def holds(source_id: int) -> bool:
        source = sources[source_id]
        active = source.status == AnimalStatus.ACTIVE.value
        if active and source.current_bucket == Bucket.QUARANTINE.value:
            still = {INVESTIGATION_OPEN, CLOSED_POSITIVE} & set(cases.get(source_id, ()))
            return bool(still) or source_id in unread
        return source_id in unread

    found: dict[int, list[str]] = {}
    for goat in animals:
        if not in_brucellosis_cohort(goat, batches.get(goat.purchase_batch_id or 0), on):
            continue
        held = [
            sources[source_id].tag_number
            for source_id, _day in met.get(goat.id, ())
            if holds(source_id)
        ]
        if held:
            found[goat.id] = sorted(held)
    return found


# ---------------------------------------------------------------------------
# The answers
# ---------------------------------------------------------------------------
async def breeding_problems(
    db: AsyncSession, farm_id: int, animals: Sequence[Animal], *, bars_only: bool = False
) -> dict[int, str]:
    """{goat: why she may not be bred} (see the module docstring); a goat that
    may be bred is absent. ``bars_only``: only what her own bars and case say
    (asked before the pen-move guards)."""
    ids = sorted({goat.id for goat in animals})
    if not ids:
        return {}
    exposed = {} if bars_only else await shed_exposure(db, farm_id, animals)
    checks = _breeding_checks(exposed, bars_only=bars_only)
    found: dict[int, str] = {}
    for animal_id, bar, code in (
        await db.execute(
            select(
                Animal.id,
                _first_bar(Animal.id),
                case(*((clause, name) for name, clause in checks), else_=None),
            ).where(Animal.farm_id == farm_id, Animal.id.in_(ids))
        )
    ).all():
        problem = bar or code
        if problem is not None:
            found[int(animal_id)] = str(problem)
    return found


async def breeding_problem(
    db: AsyncSession, animal: Animal, *, bars_only: bool = False
) -> str | None:
    problems = await breeding_problems(db, animal.farm_id, [animal], bars_only=bars_only)
    return problems.get(animal.id)


async def breeding_exposed(db: AsyncSession, farm_id: int) -> frozenset[int]:
    """The farm's goats GROUP_BRUCELLOSIS keeps from breeding
    (``may_breed_clause``)."""
    return frozenset(await shed_exposure(db, farm_id))


def left_as_a_plain_cull(animal: Animal) -> bool:
    """She left the quarantine culled with no price, no buyer and no licensed
    slaughterhouse: no live exit was judged for her (``live_exit_problem``), so
    no price may be put on it afterwards."""
    return (
        animal.status == AnimalStatus.CULLED.value
        and animal.current_bucket == Bucket.QUARANTINE.value
        and not animal.sale_price
        and not (animal.buyer_name or "").strip()
        and not (animal.status_notes or "").startswith(SLAUGHTERHOUSE_NOTE)
    )


async def live_exit_problem(
    db: AsyncSession, animal: Animal, on: date, *, due_only: bool = False
) -> tuple[str, list[str]] | None:
    """Why she may not leave the farm alive because of an unfinished test (her
    own bars and case answer before: api/animals), with the tags of the shed
    mates she waits for. ``due_only`` (a cull): only a test at the laboratory
    or due by that day."""
    due_by = on if due_only else None
    in_the_shed = (
        animal.status == AnimalStatus.ACTIVE.value
        and animal.current_bucket == Bucket.QUARANTINE.value
    )
    brucellosis, johnes, unconfirmed = (
        await db.execute(
            select(
                brucellosis_pending_clause(animal.farm_id, Animal.id, due_by=due_by),
                johnes_pending_clause(animal.farm_id, Animal.id, due_by=due_by),
                _johnes_unconfirmed(animal.farm_id, Animal.id),
            ).where(Animal.farm_id == animal.farm_id, Animal.id == animal.id)
        )
    ).one()
    asked = await _batch_still_asks(db, animal, on, due_only=due_only) if in_the_shed else set()
    if brucellosis or asked & BRUCELLOSIS_TESTS:
        return BRUCELLOSIS_PENDING, []
    if in_the_shed:
        mates = (await shed_exposure(db, animal.farm_id, [animal], leaving_on=on)).get(animal.id)
        if mates:
            return GROUP_BRUCELLOSIS, mates
    if johnes or (unconfirmed and TEST_JOHNES_PCR in asked):
        return JOHNES_PENDING, []
    return None


async def _batch_still_asks(
    db: AsyncSession, animal: Animal, on: date, *, due_only: bool
) -> set[str]:
    """The tests the open duties of her batch still ask of a goat in the shed
    (the day-1 dung, the day-30 visit, a cohort test): their samples not yet
    taken from her."""
    from .test_results import SAMPLE_STEP_KEYS, open_asks, step_asks, step_samples

    if animal.purchase_batch_id is None:
        return set()
    tasks = list(
        (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == animal.farm_id,
                    Task.purchase_batch_id == animal.purchase_batch_id,
                    Task.status == TaskStatus.PENDING.value,
                    Task.title_key.in_(sorted(SAMPLE_STEP_KEYS)),
                )
                .order_by(Task.id)
            )
        ).scalars()
    )
    found: set[str] = set()
    for task in tasks:
        if due_only and task.due_date > on:
            continue
        hers = [
            ask
            for ask in await step_asks(db, task, max(on, task.due_date))
            if ask.animal_id == animal.id and {*ask.tests, *ask.choices}
        ]
        if hers:
            for ask in open_asks(hers, await step_samples(db, task)):
                found |= {*ask.tests, *ask.choices}
    return found


__all__ = [
    "BREEDING_WORDS",
    "BRUCELLOSIS_PENDING",
    "GROUP_BRUCELLOSIS",
    "INVESTIGATION_OPEN_CODE",
    "JOHNES_PENDING",
    "MISSING_TEST_CODES",
    "SIRE_RBPT_REQUIRED",
    "SLAUGHTERHOUSE_NOTE",
    "breeding_exposed",
    "breeding_problem",
    "breeding_problems",
    "breeding_refused_text",
    "brucellosis_pending_clause",
    "johnes_pending_clause",
    "last_shared_day",
    "left_as_a_plain_cull",
    "live_exit_problem",
    "live_sale_refused_clause",
    "may_breed_clause",
    "shed_exposure",
    "untested_clause",
]
