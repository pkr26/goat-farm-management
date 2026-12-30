"""A goat's laboratory evidence, read one way (quarantine-v2 round B, repair 5).

``load_samples`` reads goats' samples (a Johne's pool counts for every goat it
names) with their live readings; ``attempts`` says how one ask stands (never
tried, answered or at the laboratory, to be asked again); ``johnes_state`` says
what a goat's own Johne's results mean (OD-19 part 3). The settle step's wants
(services/quarantine_wants), the breeding bars (services/bars) and the exit rule
(services/exits) all read these, so no two of them can disagree.

A missing, unreadable or voided result is never a negative and never a positive
(IR27): the ask it was for stands and is asked again once. Worm counts have
their own story (services/quarantine_counts).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Animal, AnimalTestResult, AnimalTestSample
from ..models.quarantine_results import (
    CONFIRMATION_TESTS,
    FEC,
    FEC_POOLED,
    INCONCLUSIVE,
    NEGATIVE,
    POSITIVE,
    SAMPLE_FAILED,
    TEST_BLOOD_SMEAR,
    TEST_JOHNES_ELISA,
    TEST_JOHNES_PCR,
    TEST_PREGNANCY_SCAN,
    TEST_RBPT,
    TEST_SKIN_SCRAPING,
)

ONE_DAY = timedelta(days=1)
# A reading that answers nothing (IR27): the ask it was for stands.
UNREADABLE: Mapping[str, frozenset[str]] = {
    TEST_JOHNES_PCR: frozenset({SAMPLE_FAILED, INCONCLUSIVE}),
    TEST_JOHNES_ELISA: frozenset({SAMPLE_FAILED, INCONCLUSIVE}),
    TEST_BLOOD_SMEAR: frozenset({SAMPLE_FAILED, INCONCLUSIVE}),
    TEST_SKIN_SCRAPING: frozenset({SAMPLE_FAILED, INCONCLUSIVE}),
    TEST_PREGNANCY_SCAN: frozenset({SAMPLE_FAILED}),
    TEST_RBPT: frozenset({SAMPLE_FAILED}),
    **{test: frozenset({SAMPLE_FAILED}) for test in CONFIRMATION_TESTS},
}


@dataclass(frozen=True)
class Reading:
    """One test's result on a sample."""

    outcome: str
    result_id: int
    on: date
    organism: str | None = None
    gestation_day: int | None = None
    gestation_confirmed: bool = False


@dataclass(frozen=True)
class SampleFact:
    """One sample of a goat (or a Johne's pool naming her), voided or not,
    with its live readings (``taken_back``: the tests whose result was voided
    and not typed again). A 'no sample today' row carries the tests its duty
    asked."""

    id: int
    goats: frozenset[int]
    own: bool
    kind: str
    on: date
    tests: tuple[str, ...]
    no_sample: bool
    voided: bool
    frozen: bool
    conflict: bool
    task_id: int | None
    readings: Mapping[str, Reading]
    taken_back: frozenset[str] = frozenset()

    @property
    def order(self) -> tuple[date, int]:
        return (self.on, self.id)

    @property
    def live(self) -> bool:
        return not self.voided

    def outcome(self, test: str) -> str | None:
        found = self.readings.get(test)
        return found.outcome if found is not None else None

    @property
    def confirmed_negative(self) -> bool:
        """Her serum's readable confirmation tests are all negative."""
        read = [
            found.outcome
            for test, found in self.readings.items()
            if test in CONFIRMATION_TESTS and found.outcome != SAMPLE_FAILED
        ]
        return bool(read) and all(outcome == NEGATIVE for outcome in read)


@dataclass(frozen=True)
class ResultFact:
    """Any result, voided or not, by what it said (the fact a duty answers)."""

    sample_id: int
    animal_id: int | None
    kind: str
    test: str
    outcome: str
    detail: str


async def load_samples(
    db: AsyncSession, farm_id: int, ids: Collection[int], batch_ids: Collection[int]
) -> tuple[dict[int, list[SampleFact]], dict[int, ResultFact]]:
    """Each goat's samples (a pool of her batch counts for every goat it
    names) and every result on them. Worm counts have their own story
    (services/quarantine_counts)."""
    samples = list(
        (
            await db.execute(
                select(AnimalTestSample)
                .where(
                    AnimalTestSample.farm_id == farm_id,
                    AnimalTestSample.kind.not_in([FEC, FEC_POOLED]),
                    or_(
                        AnimalTestSample.animal_id.in_(sorted(ids) or [0]),
                        and_(
                            AnimalTestSample.animal_id.is_(None),
                            AnimalTestSample.purchase_batch_id.in_(sorted(batch_ids) or [0]),
                        ),
                    ),
                )
                .order_by(AnimalTestSample.id)
            )
        ).scalars()
    )
    readings: dict[int, dict[str, Reading]] = defaultdict(dict)
    taken_back: dict[int, set[str]] = defaultdict(set)
    said: dict[int, ResultFact] = {}
    by_id = {sample.id: sample for sample in samples}
    for row in (
        await db.execute(
            select(AnimalTestResult)
            .where(
                AnimalTestResult.farm_id == farm_id,
                AnimalTestResult.sample_id.in_(sorted(by_id) or [0]),
            )
            .order_by(AnimalTestResult.id)
        )
    ).scalars():
        sample = by_id[row.sample_id]
        said[row.id] = ResultFact(
            sample.id,
            sample.animal_id,
            sample.kind,
            row.test,
            row.result,
            row.smear_organism or str(row.gestation_day or ""),
        )
        if row.voided_at is not None:
            taken_back[row.sample_id].add(row.test)
        elif sample.voided_at is None:
            readings[row.sample_id][row.test] = Reading(
                row.result,
                row.id,
                row.resulted_on,
                row.smear_organism,
                row.gestation_day,
                row.gestation_confirmed,
            )
    found: dict[int, list[SampleFact]] = defaultdict(list)
    for sample in samples:
        goats = (
            frozenset({sample.animal_id})
            if sample.animal_id is not None
            else frozenset(int(item) for item in sample.pool_animal_ids or [])
        )
        fact = SampleFact(
            sample.id,
            goats,
            sample.animal_id is not None,
            sample.kind,
            sample.sampled_on,
            tuple(sample.tests_requested or ()),
            sample.no_sample_reason is not None,
            sample.voided_at is not None,
            sample.stored_frozen,
            sample.outcome_note is not None,
            sample.task_id,
            readings.get(sample.id, {}),
            frozenset(taken_back.get(sample.id, set()) - set(readings.get(sample.id, {}))),
        )
        for animal_id in goats:
            found[animal_id].append(fact)
    return found, said


@dataclass(frozen=True)
class Attempts:
    """How an ask stands: never tried, answered (read, or at the lab), or to
    be asked again (``due``, the cause and why)."""

    state: Literal["NEVER", "ANSWERED", "AGAIN"]
    rows: tuple[SampleFact, ...] = ()
    due: date | None = None
    cause: str = ""
    why: str = ""

    @property
    def waiting(self) -> bool:
        return self.state == "ANSWERED" and not self.reads

    @property
    def reads(self) -> tuple[SampleFact, ...]:
        return self.rows


def attempts(
    rows: Iterable[SampleFact], kind: str, tests: Collection[str], since: date
) -> Attempts:
    """The attempts at a sample of ``kind`` for one of ``tests`` taken on or
    after ``since`` (IR27): answered by any readable or waiting one; else the
    last failed, missed or voided one is asked again, a missed one the next
    day, an unreadable one the day after its result, a voided one (the sample,
    or its result) at once. A result typed again on the same sample answers it."""
    named = sorted(
        (
            row
            for row in rows
            if row.own
            and row.kind == kind
            and row.on >= since
            and any(test in row.tests or test in row.readings for test in tests)
        ),
        key=lambda row: row.order,
    )
    live = [row for row in named if row.live]
    read: list[SampleFact] = []
    waiting = False
    for row in live:
        if row.no_sample:
            continue
        outcomes = {test: row.outcome(test) for test in tests if test in row.tests}
        outcomes |= {test: row.outcome(test) for test in tests if test in row.readings}
        if any(
            outcome is not None and outcome not in UNREADABLE.get(test, frozenset())
            for test, outcome in outcomes.items()
        ):
            read.append(row)
        elif any(
            outcome is None and test not in row.taken_back for test, outcome in outcomes.items()
        ):
            waiting = True
    if read or waiting:
        return Attempts("ANSWERED", tuple(read))
    if not named:
        return Attempts("NEVER")
    last = (live or named)[-1]
    if last.voided:
        return Attempts("AGAIN", (), last.on, f"sample:{last.id}", "VOIDED")
    if last.no_sample:
        return Attempts("AGAIN", (), last.on + ONE_DAY, f"sample:{last.id}", "MISSED")
    failed = [last.readings[test] for test in tests if test in last.readings]
    if not failed:
        return Attempts("AGAIN", (), last.on, f"sample:{last.id}", "VOIDED")
    latest = max(failed, key=lambda reading: reading.result_id)
    return Attempts("AGAIN", (), latest.on + ONE_DAY, f"result:{latest.result_id}", "UNREADABLE")


@dataclass(frozen=True)
class JohnesState:
    """What her own Johne's results say, from the samples alone.

    ``positive``: her first positive PCR; ``reactor``: the result that made
    her an unconfirmed reactor (a retest pair PCR negative, ELISA positive);
    ``asking``: the positive ELISA that still asks its pair (or her first
    PCR): one that is no part of a pair itself, and after a pair that cleared
    her, the next one; ``cleared``: an ELISA of hers did not repeat, so she is
    a Johne's suspect, since the day the pair's last result came."""

    positive: int | None = None
    reactor: int | None = None
    asking: SampleFact | None = None
    cleared: date | None = None

    @property
    def suspect(self) -> bool:
        return self.cleared is not None and self.positive is None and self.reactor is None


def johnes_state(rows: Iterable[SampleFact]) -> JohnesState:
    ordered = sorted((row for row in rows if row.own and row.live), key=lambda row: row.order)
    pcrs = [row for row in ordered if row.outcome(TEST_JOHNES_PCR) in (POSITIVE, NEGATIVE)]
    elisas = [row for row in ordered if row.outcome(TEST_JOHNES_ELISA) in (POSITIVE, NEGATIVE)]
    positive = min(
        (
            row.readings[TEST_JOHNES_PCR].result_id
            for row in pcrs
            if row.outcome(TEST_JOHNES_PCR) == POSITIVE
        ),
        default=None,
    )
    after: tuple[date, int] | None = None
    cleared: date | None = None
    while True:
        asking = next(
            (
                row
                for row in elisas
                if row.outcome(TEST_JOHNES_ELISA) == POSITIVE
                and (after is None or row.order > after)
            ),
            None,
        )
        if asking is None:
            return JohnesState(positive, None, None, cleared)
        elisa = next((row for row in elisas if row.order > asking.order), None)
        pcr = next((row for row in pcrs if row.order > asking.order), None)
        if elisa is None or pcr is None:
            return JohnesState(positive, None, asking, cleared)
        read = (elisa.readings[TEST_JOHNES_ELISA], pcr.readings[TEST_JOHNES_PCR])
        if pcr.outcome(TEST_JOHNES_PCR) == NEGATIVE and read[0].outcome == POSITIVE:
            return JohnesState(positive, max(read[0].result_id, read[1].result_id), None, cleared)
        if pcr.outcome(TEST_JOHNES_PCR) == NEGATIVE:
            cleared = max(read[0].on, read[1].on)
        after = max(elisa.order, pcr.order)


async def is_johnes_suspect(db: AsyncSession, animal: Animal) -> bool:
    """OD-19 part 3: a positive ELISA of hers did not repeat."""
    samples, _said = await load_samples(db, animal.farm_id, [animal.id], ())
    return johnes_state(samples.get(animal.id, ())).suspect


__all__ = [
    "ONE_DAY",
    "UNREADABLE",
    "Attempts",
    "JohnesState",
    "Reading",
    "ResultFact",
    "SampleFact",
    "attempts",
    "is_johnes_suspect",
    "johnes_state",
    "load_samples",
]
