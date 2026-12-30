"""What the quarantine's settle step reads (quarantine-v2 round B, repair 5).

``load_facts`` reads live evidence only (samples and their results, arrival
checks and findings, doses, stays in the shed, brucellosis cases, pregnancies)
and what people decided about a duty (a skip with a reason, a leave-out, a vet
duty's Done). It takes a fixed number of statements whatever the number of
goats, batches or duties, and its rows never grow with the farm's finished
years: a goat is read only while

* she is in the shed, was there with a goat still in it (the parasites' way
  from goat to goat), or shared it with a brucellosis case whose retest she
  still owes;
* a PENDING duty of the settle step names her;
* she was bought, is old enough to be bred, and has no negative brucellosis
  test since;
* a Johne's result of hers still asks something; or
* a sample of hers was taken or corrected in the last weeks, or the caller
  names her.

These goats are ``Facts.read``, and a rule judges them alone. The others in
``Facts.animals`` only stood in the shed within the horizon: their days there
count, but their samples, doses and finished duties are not here, and no rule
may take that for 'never tested' or 'never answered'.

Nothing older than ``HORIZON_DAYS`` is judged again: finished duties, and the
decisions on them, are kept as long (services/retention).

The rules themselves are services/quarantine_wants; services/quarantine_settle
makes the duties say what they ask.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import and_, case, cast, func, literal, null, or_, select, union_all
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import array as postgresql_array
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    Animal,
    AnimalStatus,
    AnimalTestResult,
    AnimalTestSample,
    BreedingOutcome,
    BreedingRecord,
    BrucellosisInvestigation,
    Bucket,
    BucketMove,
    KiddingRecord,
    PurchaseBatch,
    QuarantineFinding,
    QuarantineGoatCheck,
    QuarantineInspection,
    Task,
    TaskStatus,
)
from ..models.medicine_reference import ACARICIDES, TickDrug
from ..models.quarantine_results import (
    CONFIRMATION_TESTS,
    FEVER_C,
    INCONCLUSIVE,
    INSPECTION_ARRIVAL,
    INVESTIGATION_OPEN,
    JOHNES_FAECES,
    PALE_FAMACHA_MIN,
    POSITIVE,
    SAMPLE_FAILED,
    SERUM,
    TEST_JOHNES_ELISA,
    TEST_JOHNES_PCR,
    TEST_RBPT,
)
from ..utils import add_months
from .bars import BarFact, WardStay, brucellosis_negative_clause, live_bars, ward_stays
from .quarantine_steps import ward_goats
from .quarantine_treatments import (
    TICK_FEVER_EVIDENCE,
    Dose,
    FailedDose,
    VoidedDose,
    dose_history,
    qualifying_doses,
    voided_doses,
)
from .test_evidence import ResultFact, SampleFact, load_samples
from .test_results import (
    BRUCELLOSIS_RETEST_MIN_DAYS,
    BRUCELLOSIS_TEST_MIN_AGE_MONTHS,
    HERD_TEST_SAMPLE_KEY,
    VET_VISIT_KEY,
)
from .tick_checks import TickFailure, farm_tick_failures, tick_drug_of

# Finished duties are deleted after 400 days (services/retention), and the
# decisions people recorded on them with them: nothing older is judged again.
HORIZON_DAYS = 400
# A goat whose sample was taken or corrected this recently is read by the
# sweeps too: a duty the write could not book (another request held her row)
# is booked by the next one.
TOUCHED_DAYS = 30

LIVE = (TaskStatus.DONE.value, TaskStatus.VERIFIED.value)


@dataclass(frozen=True)
class ArrivalRow:
    """One goat's row of an arrival check: what was seen on her."""

    inspection_id: int
    animal_id: int
    batch_id: int
    on: date
    voided: bool
    fever: bool
    temperature: str
    signs: tuple[str, ...]
    retaken: bool
    pale: bool

    @property
    def told_signs(self) -> tuple[str, ...]:
        """The signs the vet is told of beside the fever: fast breathing alone
        is heat until her re-take once cool (R2 (1)) shows it is not."""
        real = tuple(sign for sign in self.signs if sign != "FAST_BREATHING")
        return real or (() if self.retaken else self.signs)

    @property
    def seen(self) -> frozenset[str]:
        """The facts of the row a duty may rest on."""
        found = set(self.signs)
        if self.fever:
            found.add("FEVER")
        if self.pale:
            found.add("PALE")
        return frozenset(found)


@dataclass(frozen=True)
class FindingFact:
    id: int
    animal_id: int
    batch_id: int | None
    inspection_id: int | None
    kind: str
    found_on: date
    cleared_on: date | None
    voided: bool


@dataclass(frozen=True)
class InspectionFact:
    """A batch's arrival check or day-30 visit and its two batch answers."""

    id: int
    batch_id: int
    kind: str
    on: date
    sexes_apart: bool
    footbath_done: bool | None
    voided: bool


@dataclass(frozen=True)
class CaseFact:
    """A live brucellosis investigation row."""

    id: int
    animal_id: int
    kind: str
    status: str
    started_on: date
    closed_on: date | None
    closed_by_result_id: int | None


@dataclass(frozen=True)
class PregnancyFact:
    """A breeding record that is no kidding yet: her open pregnancy, or one
    lost or closed since."""

    id: int
    doe_id: int
    served_on: date
    outcome: str
    estimated: bool
    confirmed_on: date | None
    confirmed_by: str | None
    lost_on: date | None


@dataclass
class Facts:
    """The farm's quarantine on ``day``."""

    farm_id: int
    day: date
    timezone_name: str
    animals: dict[int, Animal]
    # The goats whose own evidence, bars and finished duties are here: a rule
    # judges these alone. The others only shared the shed with somebody.
    read: frozenset[int]
    batches: dict[int, PurchaseBatch]
    present: frozenset[int]
    stays: Mapping[int, Sequence[WardStay]]
    samples: Mapping[int, Sequence[SampleFact]]
    arrivals: Mapping[int, ArrivalRow]
    findings: Sequence[FindingFact]
    inspections: Mapping[int, InspectionFact]
    # Every arrival row and result, voided ones included: the facts behind a
    # cause a finished duty still names.
    rows_of: Mapping[tuple[int, int], ArrivalRow]
    found_on: Mapping[int, frozenset[tuple[int, str]]]
    results: Mapping[int, ResultFact]
    acaricide: Mapping[int, Sequence[Dose]]
    # Her tick and mite treatments the ticks survived (R60): they never count.
    failed_dips: Mapping[int, Sequence[FailedDose]]
    ivermectin: Mapping[int, Sequence[Dose]]
    tick_fever: Mapping[int, Sequence[Dose]]
    declined: Mapping[int, Sequence[VoidedDose]]
    cases: Mapping[int, Sequence[CaseFact]]
    pregnancies: Mapping[int, Sequence[PregnancyFact]]
    kidded_on: Mapping[int, Sequence[date]]
    bars: Mapping[int, Sequence[BarFact]]
    tested_negative: frozenset[int]
    # The duties of the settle step: PENDING ones this request holds, the ids
    # of those another request holds, and finished ones that decided something.
    pending: list[Task] = field(default_factory=list)
    busy: dict[int, Task] = field(default_factory=dict)
    finished: list[Task] = field(default_factory=list)
    # A service on the farm with a bought goat that has no negative brucellosis
    # test: each of the two, with the day of the last one.
    mated: Mapping[int, date] = field(default_factory=dict)
    # What the farm's tick rechecks say (services/tick_checks): the drug its next
    # tick treatment uses, and the last one the ticks survived (None: none).
    tick_drug: TickDrug = "PYRETHROID"
    tick_failure: TickFailure | None = None
    # Batches with a day-30 visit step, and those whose visit is open.
    visits: frozenset[int] = frozenset()
    open_visits: frozenset[int] = frozenset()

    def in_shed(self, animal_id: int) -> bool:
        return animal_id in self.present

    def active(self, animal_id: int) -> bool:
        goat = self.animals.get(animal_id)
        return goat is not None and goat.status == AnimalStatus.ACTIVE.value

    def batch_of(self, animal_id: int) -> PurchaseBatch | None:
        goat = self.animals.get(animal_id)
        return self.batches.get(goat.purchase_batch_id or 0) if goat is not None else None

    def home_of(self, animal_id: int) -> PurchaseBatch | None:
        """The batch whose release takes her out of the shed: her own, or for
        a kid born there her dam's (None: a herd goat isolated there)."""
        own = self.batch_of(animal_id)
        if own is not None:
            return own
        goat = self.animals.get(animal_id)
        return self.batch_of(goat.dam_id) if goat is not None and goat.dam_id else None

    def rows(self, animal_id: int) -> Sequence[SampleFact]:
        return self.samples.get(animal_id, ())

    def open_pregnancy(self, animal_id: int) -> PregnancyFact | None:
        """Her CONFIRMED_PREGNANT record with no kidding yet, the latest."""
        found = [
            row
            for row in self.pregnancies.get(animal_id, ())
            if row.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value
        ]
        return max(found, key=lambda row: row.id) if found else None

    def pregnancy_ends(self, animal_id: int) -> list[date]:
        """Her kiddings and recorded losses."""
        lost = [row.lost_on for row in self.pregnancies.get(animal_id, ()) if row.lost_on]
        return sorted([*self.kidded_on.get(animal_id, ()), *lost])

    @property
    def tasks(self) -> list[Task]:
        return [*self.pending, *self.busy.values(), *self.finished]


# ---------------------------------------------------------------------------
# Which goats
# ---------------------------------------------------------------------------
def bought_untested_clause(farm_id: int, day: date) -> ColumnElement[bool]:
    """A goat of a purchase batch in the herd pens, old enough to be bred (or
    of unknown age, R28), a female or a male kept as a sire, with no negative
    brucellosis test since her purchase (DAHD SVTG 3.16; R44)."""
    cutoff = add_months(day, -BRUCELLOSIS_TEST_MIN_AGE_MONTHS)
    known = func.coalesce(
        Animal.date_of_birth,
        case((Animal.own_age_recorded_on.is_not(None), Animal.estimated_dob)),
    )
    return and_(
        Animal.farm_id == farm_id,
        Animal.status == AnimalStatus.ACTIVE.value,
        Animal.current_bucket != Bucket.QUARANTINE.value,
        Animal.purchase_batch_id.is_not(None),
        or_(Animal.sex == "F", Animal.retain_as_sire.is_(True)),
        or_(known.is_(None), known <= cutoff),
        ~brucellosis_negative_clause(
            Animal.farm_id, Animal.id, func.coalesce(Animal.purchase_date, date.min)
        ),
    )


async def _untested_matings(db: AsyncSession, farm_id: int, day: date) -> dict[int, date]:
    """Both goats of every farm service since the horizon in which one was
    bought and has had no negative brucellosis test since (the owner's record
    of a mating nobody chose, or a negative voided since), with its last day."""
    found: dict[int, date] = {}
    for doe_id, buck_id, served_on in (
        await db.execute(
            select(BreedingRecord.doe_id, BreedingRecord.buck_id, BreedingRecord.breeding_date)
            .join(
                Animal,
                and_(
                    Animal.farm_id == BreedingRecord.farm_id,
                    or_(
                        Animal.id == BreedingRecord.doe_id,
                        Animal.id == BreedingRecord.buck_id,
                    ),
                ),
            )
            .where(
                BreedingRecord.farm_id == farm_id,
                BreedingRecord.buck_id.is_not(None),
                BreedingRecord.breeding_date >= day - timedelta(days=HORIZON_DAYS),
                BreedingRecord.breeding_date >= func.coalesce(Animal.purchase_date, date.min),
                Animal.purchase_batch_id.is_not(None),
                ~brucellosis_negative_clause(
                    Animal.farm_id, Animal.id, func.coalesce(Animal.purchase_date, date.min)
                ),
            )
        )
    ).all():
        for goat in (int(doe_id), int(buck_id)):
            found[goat] = max(served_on, found.get(goat, date.min))
    return found


def _with_result(
    farm_id: int, test: str, outcomes: Collection[str], *more: ColumnElement[bool]
) -> ColumnElement[bool]:
    return (
        select(AnimalTestResult.id)
        .where(
            AnimalTestResult.farm_id == farm_id,
            AnimalTestResult.sample_id == AnimalTestSample.id,
            AnimalTestResult.test == test,
            AnimalTestResult.result.in_(sorted(outcomes)),
            AnimalTestResult.voided_at.is_(None),
            *more,
        )
        .correlate(AnimalTestSample)
        .exists()
    )


async def _goats_to_read(
    db: AsyncSession, farm_id: int, day: date
) -> tuple[set[int], set[int], list[list[int]]]:
    """(goats whose own evidence is read, goats that were in the shed within
    the horizon, the goats of Johne's pools that gave no clean answer), in one
    statement."""
    horizon = day - timedelta(days=HORIZON_DAYS)
    touched = day - timedelta(days=TOUCHED_DAYS)
    touched_at = datetime.combine(touched, datetime.min.time())
    none = cast(null(), JSONB)
    goat, shed, pool = literal("goat"), literal("shed"), literal("pool")
    unclean = (POSITIVE, INCONCLUSIVE, SAMPLE_FAILED)
    wanted = union_all(
        select(goat, Animal.id, none).where(bought_untested_clause(farm_id, day)),
        select(goat, AnimalTestSample.animal_id, none)
        .join(
            Animal,
            and_(
                Animal.farm_id == AnimalTestSample.farm_id,
                Animal.id == AnimalTestSample.animal_id,
            ),
        )
        .where(
            AnimalTestSample.farm_id == farm_id,
            Animal.status == AnimalStatus.ACTIVE.value,
            AnimalTestSample.voided_at.is_(None),
            AnimalTestSample.kind == SERUM,
            _with_result(farm_id, TEST_JOHNES_ELISA, (POSITIVE,)),
        ),
        select(goat, AnimalTestSample.animal_id, none).where(
            AnimalTestSample.farm_id == farm_id,
            AnimalTestSample.animal_id.is_not(None),
            or_(
                AnimalTestSample.sampled_on >= touched,
                AnimalTestSample.voided_at >= touched_at,
                select(AnimalTestResult.id)
                .where(
                    AnimalTestResult.farm_id == farm_id,
                    AnimalTestResult.sample_id == AnimalTestSample.id,
                    or_(
                        AnimalTestResult.voided_at >= touched_at,
                        AnimalTestResult.recorded_at >= touched_at,
                    ),
                )
                .correlate(AnimalTestSample)
                .exists(),
            ),
        ),
        select(shed, BucketMove.animal_id, none).where(
            BucketMove.farm_id == farm_id,
            BucketMove.from_bucket == Bucket.QUARANTINE.value,
            BucketMove.effective_date >= horizon,
        ),
        select(shed, Animal.id, none).where(
            Animal.farm_id == farm_id,
            Animal.current_bucket == Bucket.QUARANTINE.value,
            Animal.status != AnimalStatus.ACTIVE.value,
            Animal.status_date >= horizon,
        ),
        select(pool, literal(0), AnimalTestSample.pool_animal_ids).where(
            AnimalTestSample.farm_id == farm_id,
            AnimalTestSample.animal_id.is_(None),
            AnimalTestSample.kind == JOHNES_FAECES,
            AnimalTestSample.sampled_on >= horizon,
            or_(
                AnimalTestSample.voided_at.is_not(None),
                _with_result(farm_id, TEST_JOHNES_PCR, unclean),
            ),
        ),
    )
    own: set[int] = set()
    sheltered: set[int] = set()
    pools: list[list[int]] = []
    for what, animal_id, members in (await db.execute(wanted)).all():
        if what == "goat":
            own.add(int(animal_id))
        elif what == "shed":
            sheltered.add(int(animal_id))
        else:
            pools.append([int(item) for item in members or []])
    return own, sheltered, pools


async def _case_rows(
    db: AsyncSession, farm_id: int, day: date, also: Collection[int]
) -> list[CaseFact]:
    """The live investigations still open, closed within the horizon, or of a
    goat a PENDING retest names."""
    horizon = day - timedelta(days=HORIZON_DAYS)
    return [
        CaseFact(
            row.id,
            row.animal_id,
            row.kind,
            row.status,
            row.started_on,
            row.closed_on,
            row.closed_by_result_id,
        )
        for row in (
            await db.execute(
                select(BrucellosisInvestigation)
                .where(
                    BrucellosisInvestigation.farm_id == farm_id,
                    BrucellosisInvestigation.voided_at.is_(None),
                    or_(
                        BrucellosisInvestigation.status == INVESTIGATION_OPEN,
                        BrucellosisInvestigation.closed_on >= horizon,
                        BrucellosisInvestigation.animal_id.in_(sorted(also) or [0]),
                    ),
                )
                .order_by(BrucellosisInvestigation.id)
            )
        ).scalars()
    ]


async def _mates_owing_a_retest(
    db: AsyncSession, farm_id: int, first_day: date, last_day: date
) -> set[int]:
    """The active goats that were in the shed between those days and have no
    blood taken for a brucellosis test from ``last_day`` + 30 on (one that has
    owes nobody a retest)."""
    entered, left = aliased(BucketMove), aliased(BucketMove)
    shed = Bucket.QUARANTINE.value
    bled_since = (
        select(AnimalTestSample.id)
        .where(
            AnimalTestSample.farm_id == farm_id,
            AnimalTestSample.animal_id == Animal.id,
            AnimalTestSample.kind == SERUM,
            AnimalTestSample.no_sample_reason.is_(None),
            AnimalTestSample.voided_at.is_(None),
            AnimalTestSample.sampled_on >= last_day + timedelta(days=BRUCELLOSIS_RETEST_MIN_DAYS),
            AnimalTestSample.tests_requested.has_any(
                postgresql_array([TEST_RBPT, *CONFIRMATION_TESTS])
            ),
        )
        .correlate(Animal)
        .exists()
    )
    was_there = or_(
        Animal.purchase_batch_id.is_not(None),
        select(entered.id)
        .where(
            entered.farm_id == farm_id,
            entered.animal_id == Animal.id,
            or_(entered.to_bucket == shed, entered.from_bucket == shed),
        )
        .correlate(Animal)
        .exists(),
    )
    not_gone_before = or_(
        Animal.current_bucket == shed,
        select(left.id)
        .where(
            left.farm_id == farm_id,
            left.animal_id == Animal.id,
            left.from_bucket == shed,
            left.effective_date >= first_day,
        )
        .correlate(Animal)
        .exists(),
    )
    return {
        int(animal_id)
        for animal_id in (
            await db.execute(
                select(Animal.id).where(
                    Animal.farm_id == farm_id,
                    Animal.status == AnimalStatus.ACTIVE.value,
                    func.coalesce(Animal.purchase_date, Animal.date_of_birth, date.min) <= last_day,
                    was_there,
                    not_gone_before,
                    ~bled_since,
                )
            )
        ).scalars()
    }


# ---------------------------------------------------------------------------
# The duties
# ---------------------------------------------------------------------------
def named_goats(task: Task) -> list[int]:
    """The goats a duty is about: those its title_args name, else its own."""
    raw = (task.title_args or {}).get("animal_ids")
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, int) and not isinstance(item, bool)]
    return [task.animal_id] if task.animal_id is not None else []


def named_tags(task: Task) -> dict[int, str]:
    args = task.title_args or {}
    ids = [item for item in args.get("animal_ids", []) if isinstance(item, int)]
    return dict(zip(ids, [str(item) for item in args.get("tags", [])], strict=False))


async def _pending_duties(
    db: AsyncSession, farm_id: int, keys: Sequence[str]
) -> tuple[list[Task], dict[int, Task]]:
    """The PENDING duties of ``keys``: those this request now holds, and those
    another request holds (it never waits for them)."""
    where = (
        Task.farm_id == farm_id,
        Task.title_key.in_(list(keys)),
        Task.status == TaskStatus.PENDING.value,
    )
    mine = list(
        (
            await db.execute(
                select(Task)
                .where(*where)
                .order_by(Task.id)
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )
    held = {task.id for task in mine}
    others = {
        task.id: task
        for task in (await db.execute(select(Task).where(*where).order_by(Task.id))).scalars()
        if task.id not in held
    }
    return mine, others


async def _finished_duties(
    db: AsyncSession,
    farm_id: int,
    *,
    day: date,
    goat_keys: Sequence[str],
    shed_keys: Sequence[str],
    farm_keys: Sequence[str],
    batch_ids: Collection[int],
    animal_ids: Collection[int],
) -> tuple[list[Task], set[int], set[int]]:
    """The finished duties that may have decided something, and the batches
    with a day-30 visit step (every one; the open ones)."""
    horizon = day - timedelta(days=HORIZON_DAYS)
    decided = or_(
        and_(Task.status == TaskStatus.SKIPPED.value, Task.skipped_by_id.is_not(None)),
        Task.status.in_(list(LIVE)),
        Task.title_args.has_key("left_out"),
    )
    about = or_(
        and_(
            Task.title_key.in_(list(goat_keys)),
            or_(
                Task.animal_id.in_(sorted(animal_ids) or [0]),
                Task.purchase_batch_id.in_(sorted(batch_ids) or [0]),
            ),
        ),
        and_(Task.title_key.in_(list(shed_keys)), Task.due_date >= horizon),
        Task.title_key.in_(list(farm_keys)),
    )
    rows = list(
        (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == farm_id,
                    or_(
                        and_(Task.status != TaskStatus.PENDING.value, decided, about),
                        and_(
                            Task.title_key == VET_VISIT_KEY,
                            Task.purchase_batch_id.in_(sorted(batch_ids) or [0]),
                        ),
                    ),
                )
                .order_by(Task.id)
            )
        ).scalars()
    )
    visits = [task for task in rows if task.title_key == VET_VISIT_KEY]
    return (
        [task for task in rows if task.title_key != VET_VISIT_KEY],
        {int(task.purchase_batch_id or 0) for task in visits},
        {
            int(task.purchase_batch_id or 0)
            for task in visits
            if task.status == TaskStatus.PENDING.value
        },
    )


# ---------------------------------------------------------------------------
# The evidence
# ---------------------------------------------------------------------------
def fever_of(temperature: object, recheck: object, signs: Iterable[str]) -> tuple[bool, object]:
    """R2 (1): whether her reading is a fever, and the reading shown. A hot
    goat whose only sign is fast breathing is judged by her re-take once cool."""
    alone = set(signs) == {"FAST_BREATHING"}
    shown = recheck if recheck is not None else temperature
    if temperature is None or temperature < FEVER_C:  # type: ignore[operator]
        return False, shown
    if alone and recheck is not None:
        return bool(recheck >= FEVER_C), shown  # type: ignore[operator]
    return True, shown


async def _inspections(
    db: AsyncSession, farm_id: int, batch_ids: Collection[int]
) -> tuple[dict[int, InspectionFact], dict[tuple[int, int], ArrivalRow], list[FindingFact]]:
    """The arrival checks and day-30 visits of these batches, their goats'
    rows and the findings, voided ones included."""
    wanted = sorted(batch_ids) or [0]
    checks = {
        row.id: InspectionFact(
            row.id,
            row.purchase_batch_id,
            row.kind,
            row.inspected_on,
            bool(row.sexes_apart),
            row.footbath_done,
            row.voided_at is not None,
        )
        for row in (
            await db.execute(
                select(QuarantineInspection).where(
                    QuarantineInspection.farm_id == farm_id,
                    QuarantineInspection.purchase_batch_id.in_(wanted),
                )
            )
        ).scalars()
    }
    findings = [
        FindingFact(
            row.id,
            row.animal_id,
            row.purchase_batch_id,
            row.inspection_id,
            row.kind,
            row.found_on,
            row.cleared_on,
            row.voided_at is not None,
        )
        for row in (
            await db.execute(
                select(QuarantineFinding)
                .where(
                    QuarantineFinding.farm_id == farm_id,
                    QuarantineFinding.purchase_batch_id.in_(wanted),
                )
                .order_by(QuarantineFinding.id)
            )
        ).scalars()
    ]
    ticked_pale = {(item.inspection_id, item.animal_id) for item in findings if item.kind == "PALE"}
    rows: dict[tuple[int, int], ArrivalRow] = {}
    for row in (
        await db.execute(
            select(QuarantineGoatCheck).where(
                QuarantineGoatCheck.farm_id == farm_id,
                QuarantineGoatCheck.inspection_id.in_(
                    [check.id for check in checks.values() if check.kind == INSPECTION_ARRIVAL]
                    or [0]
                ),
            )
        )
    ).scalars():
        check = checks[row.inspection_id]
        signs = tuple(str(sign) for sign in row.hold_signs or ())
        fever, shown = fever_of(row.temperature_c, row.recheck_temperature_c, signs)
        rows[(check.id, row.animal_id)] = ArrivalRow(
            check.id,
            row.animal_id,
            check.batch_id,
            check.on,
            check.voided,
            fever,
            str(shown),
            signs,
            row.recheck_temperature_c is not None,
            (row.famacha or 0) >= PALE_FAMACHA_MIN or (check.id, row.animal_id) in ticked_pale,
        )
    return checks, rows, findings


async def _pregnancies(
    db: AsyncSession, farm_id: int, ids: Collection[int]
) -> tuple[dict[int, list[PregnancyFact]], dict[int, list[date]]]:
    wanted = sorted(ids) or [0]
    records: dict[int, list[PregnancyFact]] = defaultdict(list)
    kidded: dict[int, list[date]] = defaultdict(list)
    for row, born_on in (
        await db.execute(
            select(BreedingRecord, KiddingRecord.date)
            .outerjoin(
                KiddingRecord,
                and_(
                    KiddingRecord.farm_id == BreedingRecord.farm_id,
                    KiddingRecord.breeding_record_id == BreedingRecord.id,
                ),
            )
            .where(BreedingRecord.farm_id == farm_id, BreedingRecord.doe_id.in_(wanted))
            .order_by(BreedingRecord.id)
        )
    ).all():
        if born_on is not None:
            kidded[row.doe_id].append(born_on)
            continue
        records[row.doe_id].append(
            PregnancyFact(
                row.id,
                row.doe_id,
                row.breeding_date,
                row.outcome,
                bool(row.service_date_estimated),
                row.ultrasound_result_date,
                row.confirmed_by,
                row.loss_date,
            )
        )
    return records, kidded


async def _tested_negative(db: AsyncSession, farm_id: int, ids: Collection[int]) -> frozenset[int]:
    """Those of these goats that are brucellosis negative since their purchase."""
    return frozenset(
        (
            await db.execute(
                select(Animal.id).where(
                    Animal.farm_id == farm_id,
                    Animal.id.in_(sorted(ids) or [0]),
                    brucellosis_negative_clause(
                        Animal.farm_id, Animal.id, func.coalesce(Animal.purchase_date, date.min)
                    ),
                )
            )
        ).scalars()
    )


async def _animals(db: AsyncSession, farm_id: int, ids: Collection[int]) -> dict[int, Animal]:
    """These goats, and the dams of the kids among them."""
    kid = aliased(Animal)
    wanted = sorted(ids) or [0]
    dams = select(kid.dam_id).where(
        kid.farm_id == farm_id, kid.id.in_(wanted), kid.dam_id.is_not(None)
    )
    return {
        goat.id: goat
        for goat in (
            await db.execute(
                select(Animal)
                .where(Animal.farm_id == farm_id, or_(Animal.id.in_(wanted), Animal.id.in_(dams)))
                .order_by(Animal.id)
            )
        ).scalars()
    }


def shed_company(stays: Mapping[int, Sequence[WardStay]], present: Collection[int]) -> set[int]:
    """The goats whose days in the shed join up, one stay to the next, with
    those of a goat there now."""
    spells = sorted(
        (
            (stay.start, stay.end or date.max, animal_id)
            for animal_id in stays
            for stay in stays[animal_id]
        ),
        key=lambda item: (item[0], item[1]),
    )
    group: set[int] = set()
    until = date.min
    for start, end, animal_id in spells:
        if start > until:
            group = set()
        group.add(animal_id)
        until = max(until, end)
    return group if until == date.max and group & set(present) else set()


async def load_facts(
    db: AsyncSession,
    farm_id: int,
    *,
    day: date,
    timezone_name: str,
    goat_keys: Sequence[str],
    shed_keys: Sequence[str],
    farm_keys: Sequence[str],
    form_keys: Sequence[str],
    animal_ids: Collection[int] = (),
) -> Facts:
    """The farm's quarantine on ``day`` (see the module docstring)."""
    here = await ward_goats(db, farm_id)
    present = frozenset(goat.id for goat in here)
    pending, busy = await _pending_duties(
        db, farm_id, sorted({*goat_keys, *shed_keys, *farm_keys, *form_keys})
    )
    named = {goat for task in (*pending, *busy.values()) for goat in named_goats(task)}
    retested_for = {
        int(cause.partition(":")[2])
        for task in (*pending, *busy.values())
        for cause in _causes(task)
        if cause.startswith("case-retest:") and cause.partition(":")[2].isdigit()
    }
    own, sheltered, pools = await _goats_to_read(db, farm_id, day)
    mated = await _untested_matings(db, farm_id, day)
    own |= (
        present | named | set(animal_ids) | {goat for pool in pools for goat in pool} | set(mated)
    )
    cases = await _case_rows(db, farm_id, day, retested_for)
    reactors = {row.animal_id for row in cases}
    own |= reactors
    animals = await _animals(db, farm_id, own | sheltered)
    stays = await ward_stays(db, farm_id, list(animals.values()))
    spells = [stay for goat in reactors for stay in stays.get(goat, ())]
    mates = await _mates_owing_a_retest(
        db,
        farm_id,
        min((stay.start for stay in spells), default=date.max),
        max((stay.end or day for stay in spells), default=date.min + timedelta(days=1)),
    )
    late = mates - set(animals)
    if late:
        animals |= await _animals(db, farm_id, late)
        stays = {**stays, **await ward_stays(db, farm_id, [animals[goat] for goat in late])}
    own |= mates
    company = shed_company(stays, present)
    read = sorted(goat for goat in (own | company) if goat in animals)
    batch_ids = {
        int(animals[goat].purchase_batch_id or 0)
        for goat in read
        if animals[goat].purchase_batch_id
    } | {
        int(animals[dam].purchase_batch_id or 0)
        for goat in read
        if (dam := animals[goat].dam_id) in animals and animals[dam].purchase_batch_id
    }
    finished, visits, open_visits = await _finished_duties(
        db,
        farm_id,
        day=day,
        goat_keys=goat_keys,
        shed_keys=shed_keys,
        farm_keys=farm_keys,
        batch_ids=batch_ids,
        animal_ids=read,
    )
    batches = {
        batch.id: batch
        for batch in (
            await db.execute(
                select(PurchaseBatch).where(
                    PurchaseBatch.farm_id == farm_id,
                    PurchaseBatch.id.in_(
                        sorted(batch_ids | {task.purchase_batch_id or 0 for task in pending})
                    ),
                )
            )
        ).scalars()
    }
    samples, said = await load_samples(db, farm_id, read, batch_ids)
    inspections, rows_of, findings = await _inspections(db, farm_id, batch_ids)
    pregnancies, kidded_on = await _pregnancies(db, farm_id, read)
    found_on: dict[int, set[tuple[int, str]]] = defaultdict(set)
    for item in findings:
        if item.inspection_id is not None:
            found_on[item.inspection_id].add((item.animal_id, item.kind))
    by_goat: dict[int, list[CaseFact]] = defaultdict(list)
    for case_row in cases:
        by_goat[case_row.animal_id].append(case_row)
    acaricide, failed_dips = await dose_history(db, farm_id, read, ACARICIDES, since=date.min)
    tick_failures = await farm_tick_failures(db, farm_id)
    return Facts(
        farm_id=farm_id,
        day=day,
        timezone_name=timezone_name,
        animals=animals,
        read=frozenset(read),
        batches=batches,
        present=present,
        stays=stays,
        samples=samples,
        arrivals={row.animal_id: row for row in rows_of.values() if not row.voided},
        findings=[item for item in findings if not item.voided],
        inspections=inspections,
        rows_of=rows_of,
        found_on={key: frozenset(value) for key, value in found_on.items()},
        results=said,
        acaricide=acaricide,
        failed_dips=failed_dips,
        ivermectin=await qualifying_doses(db, farm_id, read, ("ivermectin",), since=date.min),
        tick_fever=await qualifying_doses(db, farm_id, read, TICK_FEVER_EVIDENCE, since=date.min),
        # Voided with 'ask for it again' unticked: a person's decision.
        declined={
            goat_id: [dose for dose in doses if not dose.asks_again]
            for goat_id, doses in (await voided_doses(db, farm_id, read)).items()
        },
        cases=by_goat,
        pregnancies=pregnancies,
        kidded_on=kidded_on,
        bars=await live_bars(db, farm_id, read),
        tested_negative=await _tested_negative(db, farm_id, read),
        pending=pending,
        busy=busy,
        finished=finished,
        mated=mated,
        tick_drug=tick_drug_of(tick_failures),
        tick_failure=max(
            tick_failures.values(), key=lambda item: (item.on, item.check_id), default=None
        ),
        visits=frozenset(visits),
        open_visits=frozenset(open_visits),
    )


def _causes(task: Task) -> list[str]:
    from .quarantine_steps import task_sources

    return task_sources(task)


__all__ = [
    "HERD_TEST_SAMPLE_KEY",
    "HORIZON_DAYS",
    "ArrivalRow",
    "CaseFact",
    "Facts",
    "FindingFact",
    "InspectionFact",
    "PregnancyFact",
    "bought_untested_clause",
    "fever_of",
    "load_facts",
    "named_goats",
    "named_tags",
    "shed_company",
]
