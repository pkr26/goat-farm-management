"""One goat's brucellosis case, replayed from her live evidence
(quarantine-v2 round B, repair 1: design D2; R40, R43; WOAH 3.1.4).

The case is never a one-shot effect of its first result. ``replay`` reads,
whatever their dates and whatever a stored row's ``started_on``:

* suspect triggers: her live ORCHITIS findings (round E adds abortions);
* reactor triggers: a live RBPT POSITIVE or INCONCLUSIVE, and a live iELISA
  or CFT INCONCLUSIVE (the plan's conservative reading), dated by the
  sample's ``sampled_on``;
* positive confirmations: a live iELISA or CFT POSITIVE;
* serologies, per live serum sample: confirmed-negative when its readable
  iELISA/CFT results are all NEGATIVE (the confirmation decides over the
  screen: 'RBPT+ with iELISA negative twice 30+ days apart' is the register's
  release text); negative when it has no confirmation result and a live
  NEGATIVE RBPT. A test the laboratory could not read (SAMPLE_FAILED) is no
  result (repair 5; WOAH Manual 3.1.4: a serum that is anti-complementary
  gives no CFT reading): it neither clears her nor cancels another test of
  the same serum;
* her departure (status not ACTIVE, dated by ``status_date``).

In date order (on one date: triggers, then positives, then negatives, then
the departure):

* a trigger with no open episode opens one (its kind the first trigger's,
  ORCHITIS or RBPT_REACTOR; a reactor episode is anchored on its first
  reactor trigger); a reactor trigger joins an open episode and makes it a
  reactor episode, the anchor staying the first (a later RBPT positive never
  restarts the count); an inconclusive confirmation also restarts the
  negative pair;
* a positive confirmation closes the episode POSITIVE (one opens first when
  none is) and ends the replay: a confirmed positive stays one until that
  result is voided, whatever is read later (IR28);
* a reactor episode closes NEGATIVE on two confirmed-negative serologies
  n1 < n2, n1 on or after the anchor and after the latest inconclusive
  confirmation, n2 >= n1 + 30 (R40 (2));
* a suspect-only episode closes NEGATIVE on two negative serologies s1 < s2
  on or after its start, s2 >= s1 + 30 and s2 confirmed (R43's 'confirm',
  read strictly);
* an episode opened by a reactor trigger after an earlier reactor episode of
  hers closed NEGATIVE (a known false-positive reactor) closes on one
  confirmed-negative serology on or after its anchor (the conservative
  reading of the release text; for sign-off);
* a departure while an episode is open closes it LEFT_HERD.

* a reactor that shared the shed with a goat the laboratory confirmed positive
  is not cleared by an iELISA (``clears_beside_a_confirmed_case``; repair 5):
  the close that would clear her closes POSITIVE on her RBPT.

``settle_cases`` reconciles the append-only rows to the replay (voids and
closes before inserts, so the one-open index never fails) and re-points the
duties of a replaced open row. What the case asks next, the keep-apart duty,
the written report and the retest of the goats she shared the shed with are
wants of the one settle step (services/quarantine_wants).

``is_reactor_case`` is the one reactor test (the batch view, round C's
BRUCELLOSIS_CONFIRMING and COHORT_RETEST); no other module compares an
investigation's kind with RBPT_REACTOR (tests/test_brucellosis_reactor_census).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Animal,
    AnimalStatus,
    AnimalTestResult,
    AnimalTestSample,
    BrucellosisInvestigation,
    Bucket,
    QuarantineFinding,
    Task,
    TaskStatus,
)
from ..models.quarantine_results import (
    CONFIRMATION_TESTS,
    INCONCLUSIVE,
    INVESTIGATION_OPEN,
    NEGATIVE,
    POSITIVE,
    SAMPLE_FAILED,
    SERUM,
    TEST_RBPT,
)
from ..utils import utcnow

ORCHITIS = "ORCHITIS"
RBPT_REACTOR = "RBPT_REACTOR"
CLOSED_NEGATIVE = "NEGATIVE"
CLOSED_POSITIVE = "POSITIVE"
LEFT_HERD = "LEFT_HERD"
RETEST_MIN_DAYS = 30
CASE_VOID_REASON = "Re-judged from the live results"
CASE_CLOSED_SKIP_REASON = "The brucellosis case it belonged to closed or was corrected"
CASE_ASK_MOVED_SKIP_REASON = "The brucellosis case asks another test now"
# WOAH Manual 3.1.4, Table 1 note (c)
# (www.woah.org/fileadmin/Home/eng/Health_standards/tahm/3.01.04_BRUCELLOSIS.pdf):
# 'In infected herds/flocks, a positive
# result to any serological test may be considered as confirmation of a clinical
# case. Any reactor in any serological test should be considered to be infected
# even in the absence of clinical signs.' A register contradiction, for the
# owner's sign-off (docs/clinical-signoff.md): turn this off and a reactor
# beside a confirmed case is cleared by two negative iELISAs like any other.
REACTOR_BESIDE_A_CONFIRMED_CASE_IS_POSITIVE = True

_ORDER_TRIGGER = 0
_ORDER_POSITIVE = 1
_ORDER_NEGATIVE = 2
_ORDER_DEPARTURE = 3


# ---------------------------------------------------------------------------
# The pure replay
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Serology:
    """One live serum sample's brucellosis results, judged."""

    sample_id: int
    on: date
    reactor: bool = False
    inconclusive_confirmation: bool = False
    positive_result_id: int | None = None
    negative: bool = False
    confirmed: bool = False
    deciding_result_id: int | None = None
    trigger_result_id: int | None = None
    # Her live POSITIVE RBPT on this serum (repair 5).
    rbpt_positive_id: int | None = None


@dataclass(frozen=True)
class CaseEvidence:
    """What the replay reads of one goat."""

    findings: tuple[tuple[date, int], ...] = ()
    serologies: tuple[Serology, ...] = ()
    departed_on: date | None = None


@dataclass
class Episode:
    """One replayed episode of her case."""

    start: date
    kind: str
    reactor: bool
    anchor: date | None
    post_false_positive: bool = False
    last_inconclusive: date | None = None
    status: str = INVESTIGATION_OPEN
    closed_on: date | None = None
    closed_by_result_id: int | None = None
    source_result_id: int | None = None
    source_finding_id: int | None = None
    negatives: list[tuple[date, bool, int | None]] = field(default_factory=list)
    open_at_departure: bool = False
    # Her first POSITIVE RBPT of the episode (repair 5).
    rbpt_positive_id: int | None = None

    @property
    def is_open(self) -> bool:
        return self.status == INVESTIGATION_OPEN


def judge_serum(sample_id: int, on: date, results: Sequence[tuple[str, str, int]]) -> Serology:
    """A serum sample's live (test, result, result id) brucellosis results,
    those the laboratory could read."""
    read = [row for row in results if row[1] != SAMPLE_FAILED]
    rbpt = [(outcome, rid) for test, outcome, rid in read if test == TEST_RBPT]
    confirmations = [(outcome, rid) for test, outcome, rid in read if test in CONFIRMATION_TESTS]
    positives = sorted(rid for outcome, rid in confirmations if outcome == POSITIVE)
    inconclusive = any(outcome == INCONCLUSIVE for outcome, _rid in confirmations)
    rbpt_reactor = [rid for outcome, rid in rbpt if outcome in (POSITIVE, INCONCLUSIVE)]
    reactor = bool(rbpt_reactor) or inconclusive or bool(positives)
    trigger = (
        min(rbpt_reactor)
        if rbpt_reactor
        else positives[0]
        if positives
        else min((rid for outcome, rid in confirmations if outcome == INCONCLUSIVE), default=None)
    )
    negative = False
    confirmed = False
    deciding: int | None = None
    if confirmations:
        if all(outcome == NEGATIVE for outcome, _rid in confirmations):
            negative = confirmed = True
            deciding = max(rid for _outcome, rid in confirmations)
    elif rbpt and all(outcome == NEGATIVE for outcome, _rid in rbpt):
        negative = True
        deciding = max(rid for _outcome, rid in rbpt)
    return Serology(
        sample_id=sample_id,
        on=on,
        reactor=reactor,
        inconclusive_confirmation=inconclusive,
        positive_result_id=positives[0] if positives else None,
        negative=negative,
        confirmed=confirmed,
        deciding_result_id=deciding,
        trigger_result_id=trigger,
        rbpt_positive_id=min((rid for outcome, rid in rbpt if outcome == POSITIVE), default=None),
    )


def replay(evidence: CaseEvidence) -> list[Episode]:
    """Her episodes in date order (see the module docstring)."""
    events: list[tuple[date, int, int, str, object]] = []
    for found_on, finding_id in evidence.findings:
        events.append((found_on, _ORDER_TRIGGER, finding_id, "suspect", finding_id))
    for serology in evidence.serologies:
        if serology.reactor:
            events.append((serology.on, _ORDER_TRIGGER, serology.sample_id, "reactor", serology))
        if serology.positive_result_id is not None:
            events.append((serology.on, _ORDER_POSITIVE, serology.sample_id, "positive", serology))
        if serology.negative:
            events.append((serology.on, _ORDER_NEGATIVE, serology.sample_id, "negative", serology))
    if evidence.departed_on is not None:
        events.append((evidence.departed_on, _ORDER_DEPARTURE, 0, "departure", None))
    events.sort(key=lambda item: (item[0], item[1], item[2]))
    episodes: list[Episode] = []
    current: Episode | None = None
    false_positive_known = False
    for on, _order, _tie, kind, payload in events:
        if kind == "suspect":
            if current is None:
                current = Episode(
                    start=on,
                    kind=ORCHITIS,
                    reactor=False,
                    anchor=None,
                    source_finding_id=int(payload) if isinstance(payload, int) else None,
                )
            continue
        if kind == "reactor":
            if not isinstance(payload, Serology):
                continue
            if current is None:
                current = Episode(
                    start=on,
                    kind=RBPT_REACTOR,
                    reactor=True,
                    anchor=on,
                    post_false_positive=false_positive_known,
                    source_result_id=payload.trigger_result_id,
                )
            elif not current.reactor:
                current.reactor = True
                current.anchor = on
            if payload.inconclusive_confirmation:
                current.last_inconclusive = on
            if current.rbpt_positive_id is None:
                current.rbpt_positive_id = payload.rbpt_positive_id
            continue
        if kind == "positive":
            if not isinstance(payload, Serology):
                continue
            if current is None:
                current = Episode(
                    start=on,
                    kind=RBPT_REACTOR,
                    reactor=True,
                    anchor=on,
                    source_result_id=payload.positive_result_id,
                )
            current.status = CLOSED_POSITIVE
            current.closed_on = max(on, current.start)
            current.closed_by_result_id = payload.positive_result_id
            episodes.append(current)
            return episodes
        if kind == "negative":
            if not isinstance(payload, Serology):
                continue
            if current is None:
                continue
            current.negatives.append((on, payload.confirmed, payload.deciding_result_id))
            if _closes(current, on, payload.confirmed):
                current.status = CLOSED_NEGATIVE
                current.closed_on = max(on, current.start)
                current.closed_by_result_id = payload.deciding_result_id
                if current.reactor:
                    false_positive_known = True
                episodes.append(current)
                current = None
            continue
        if kind == "departure" and current is not None:
            current.status = LEFT_HERD
            current.closed_on = max(on, current.start)
            current.open_at_departure = True
            episodes.append(current)
            current = None
    if current is not None:
        episodes.append(current)
    return episodes


def _eligible_confirmed(episode: Episode) -> list[date]:
    """A reactor episode's confirmed negatives on or after its anchor and
    after its latest inconclusive confirmation."""
    anchor = episode.anchor or episode.start
    return [
        on
        for on, confirmed, _rid in episode.negatives
        if confirmed
        and on >= anchor
        and (episode.last_inconclusive is None or on > episode.last_inconclusive)
    ]


def _closes(episode: Episode, on: date, confirmed: bool) -> bool:
    gap = timedelta(days=RETEST_MIN_DAYS)
    if episode.reactor:
        eligible = _eligible_confirmed(episode)
        if on not in eligible:
            return False
        if episode.post_false_positive:
            return True
        return any(first <= on - gap for first in eligible)
    if not confirmed:
        return False
    return any(
        first <= on - gap for first, _confirmed, _rid in episode.negatives if first >= episode.start
    )


@dataclass(frozen=True)
class CaseAsk:
    """The open episode's next sample: ``key`` (a protocol step key), due
    ``due``, not before ``not_before``; ``confirm``: the second serology of
    a suspected case (RBPT and iELISA or CFT on one serum)."""

    key: str
    due: date
    not_before: date
    confirm: bool = False


def next_ask(episode: Episode, business_day: date) -> CaseAsk | None:
    """What the open episode asks next (design D2)."""
    from .test_results import CONFIRM_KEY, RBPT_KEY, RECONFIRM_KEY

    if not episode.is_open:
        return None
    gap = timedelta(days=RETEST_MIN_DAYS)
    if episode.reactor:
        anchor = episode.anchor or episode.start
        eligible = _eligible_confirmed(episode)
        if episode.post_false_positive or not eligible:
            floor = anchor
            if episode.last_inconclusive is not None and not eligible:
                floor = max(anchor, episode.last_inconclusive + timedelta(days=1))
            return CaseAsk(CONFIRM_KEY, max(business_day, floor), floor)
        first = min(eligible)
        return CaseAsk(RECONFIRM_KEY, max(business_day, first + gap), first + gap)
    negatives = [
        (on, confirmed) for on, confirmed, _rid in episode.negatives if on >= episode.start
    ]
    if not negatives:
        return CaseAsk(RBPT_KEY, max(business_day, episode.start), episode.start)
    first = min(on for on, _confirmed in negatives)
    if any(on >= first + gap for on, _confirmed in negatives):
        # A negative 30+ days later that carried no confirmation: confirm it.
        return CaseAsk(CONFIRM_KEY, max(business_day, first + gap), first + gap)
    return CaseAsk(RBPT_KEY, max(business_day, first + gap), first + gap, confirm=True)


# ---------------------------------------------------------------------------
# Loading her evidence
# ---------------------------------------------------------------------------
async def _evidence_of(
    db: AsyncSession, farm_id: int, animals: Sequence[Animal]
) -> dict[int, CaseEvidence]:
    """Each goat's live ORCHITIS findings, live serum samples with their live
    brucellosis results, and her departure (see the module docstring), in two
    statements."""
    ids = sorted({animal.id for animal in animals}) or [0]
    findings: dict[int, list[tuple[date, int]]] = defaultdict(list)
    for animal_id, found_on, finding_id in (
        await db.execute(
            select(QuarantineFinding.animal_id, QuarantineFinding.found_on, QuarantineFinding.id)
            .where(
                QuarantineFinding.farm_id == farm_id,
                QuarantineFinding.animal_id.in_(ids),
                QuarantineFinding.kind == ORCHITIS,
                QuarantineFinding.voided_at.is_(None),
            )
            .order_by(QuarantineFinding.found_on, QuarantineFinding.id)
        )
    ).all():
        findings[int(animal_id)].append((found_on, int(finding_id)))
    read: dict[int, dict[int, tuple[date, list[tuple[str, str, int]]]]] = defaultdict(dict)
    for animal_id, sample_id, sampled_on, test, outcome, result_id in (
        await db.execute(
            select(
                AnimalTestSample.animal_id,
                AnimalTestSample.id,
                AnimalTestSample.sampled_on,
                AnimalTestResult.test,
                AnimalTestResult.result,
                AnimalTestResult.id,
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
                AnimalTestSample.animal_id.in_(ids),
                AnimalTestSample.kind == SERUM,
                AnimalTestSample.voided_at.is_(None),
                AnimalTestResult.voided_at.is_(None),
                AnimalTestResult.test.in_([TEST_RBPT, *CONFIRMATION_TESTS]),
            )
            .order_by(AnimalTestSample.sampled_on, AnimalTestSample.id, AnimalTestResult.id)
        )
    ).all():
        entry = read[int(animal_id)].setdefault(int(sample_id), (sampled_on, []))
        entry[1].append((str(test), str(outcome), int(result_id)))

    def left_on(animal: Animal) -> date | None:
        """The day she left the herd (none on record: the last day anything was
        found of her)."""
        if animal.status == AnimalStatus.ACTIVE.value:
            return None
        seen = [on for on, _finding in findings.get(animal.id, ())]
        seen += [on for on, _results in read.get(animal.id, {}).values()]
        return animal.status_date or max(seen, default=date.min)

    return {
        animal.id: CaseEvidence(
            findings=tuple(findings.get(animal.id, ())),
            serologies=tuple(
                judge_serum(sample_id, on, results)
                for sample_id, (on, results) in read.get(animal.id, {}).items()
            ),
            departed_on=left_on(animal),
        )
        for animal in animals
    }


def clears_beside_a_confirmed_case(
    episode: Episode, serologies: Sequence[Serology], shared: Sequence[date | None]
) -> bool:
    """Whether two negative iELISAs may clear this reactor, ``shared`` being
    the last day she shared the shed with each goat the laboratory confirmed
    positive (None: they share it still). Only a laboratory-confirmed goat
    counts, so the rule never spreads from reactor to reactor; and a goat that
    reacts after her own clean retest (30 or more days after that last day) is
    judged alone."""
    if not REACTOR_BESIDE_A_CONFIRMED_CASE_IS_POSITIVE or episode.rbpt_positive_id is None:
        return True
    reacted_on = episode.anchor or episode.start
    gap = timedelta(days=RETEST_MIN_DAYS)
    return all(
        last is not None
        and any(
            serology.negative and last + gap <= serology.on < reacted_on for serology in serologies
        )
        for last in shared
    )


async def _shared_with_confirmed(
    db: AsyncSession, farm_id: int, animals: Sequence[Animal]
) -> dict[int, list[date | None]]:
    """For each goat, the last day she shared the shed with each other goat a
    confirmation test found positive (None: they share it still)."""
    from .bars import ward_stays

    confirmed = list(
        (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == farm_id,
                    Animal.id.in_(
                        select(AnimalTestSample.animal_id)
                        .join(
                            AnimalTestResult,
                            and_(
                                AnimalTestResult.farm_id == AnimalTestSample.farm_id,
                                AnimalTestResult.sample_id == AnimalTestSample.id,
                            ),
                        )
                        .where(
                            AnimalTestSample.farm_id == farm_id,
                            AnimalTestSample.voided_at.is_(None),
                            AnimalTestResult.voided_at.is_(None),
                            AnimalTestResult.test.in_(sorted(CONFIRMATION_TESTS)),
                            AnimalTestResult.result == POSITIVE,
                        )
                    ),
                )
                .order_by(Animal.id)
            )
        ).scalars()
    )
    everyone = {goat.id: goat for goat in (*animals, *confirmed)}
    stays = await ward_stays(db, farm_id, list(everyone.values()))
    found: dict[int, list[date | None]] = {}
    for animal in animals:
        for other in confirmed:
            if other.id == animal.id:
                continue
            ends = [
                min((stay.end for stay in (mine, hers) if stay.end is not None), default=date.max)
                for mine in stays.get(animal.id, ())
                for hers in stays.get(other.id, ())
                if mine.meets(hers)
            ]
            if ends:
                last = max(ends)
                found.setdefault(animal.id, []).append(None if last == date.max else last)
    return found


async def episodes_of(
    db: AsyncSession, farm_id: int, animals: Sequence[Animal]
) -> dict[int, list[Episode]]:
    """Each goat's replayed episodes, the shed-mate rule applied."""
    evidence = await _evidence_of(db, farm_id, animals)
    found = {animal.id: replay(evidence[animal.id]) for animal in animals}
    cleared = [
        animal
        for animal in animals
        if any(
            episode.status == CLOSED_NEGATIVE and episode.rbpt_positive_id is not None
            for episode in found[animal.id]
        )
    ]
    if not cleared:
        return found
    shared = await _shared_with_confirmed(db, farm_id, cleared)
    for animal in cleared:
        for index, episode in enumerate(found[animal.id]):
            if (
                episode.status == CLOSED_NEGATIVE
                and animal.id in shared
                and not clears_beside_a_confirmed_case(
                    episode, evidence[animal.id].serologies, shared[animal.id]
                )
            ):
                infected = replace(
                    episode, status=CLOSED_POSITIVE, closed_by_result_id=episode.rbpt_positive_id
                )
                found[animal.id] = [*found[animal.id][:index], infected]
                break
    return found


async def case_episodes(db: AsyncSession, farm_id: int, animal: Animal) -> list[Episode]:
    return (await episodes_of(db, farm_id, [animal]))[animal.id]


def _matches(row: BrucellosisInvestigation, episode: Episode) -> bool:
    return row.started_on == episode.start and row.kind == episode.kind


async def is_reactor_case(db: AsyncSession, row: BrucellosisInvestigation) -> bool:
    """IR18: the one reactor test of a stored investigation row: whether her
    replayed episode for it is a reactor episode."""
    animal = await db.get(Animal, row.animal_id)
    if animal is None or animal.farm_id != row.farm_id:
        return False
    for episode in await case_episodes(db, row.farm_id, animal):
        if _matches(row, episode):
            return episode.reactor
    return False


# ---------------------------------------------------------------------------
# Reconcile and its duties
# ---------------------------------------------------------------------------
def _agree(rows: Sequence[BrucellosisInvestigation], episodes: Sequence[Episode]) -> bool:
    """Her live rows already say what the replay says."""
    return len(rows) == len(episodes) and all(
        _matches(row, episode)
        and row.status == episode.status
        and row.closed_on == episode.closed_on
        and row.closed_by_result_id == episode.closed_by_result_id
        for row, episode in zip(rows, episodes, strict=True)
    )


async def settle_cases(
    db: AsyncSession, farm_id: int, animals: Sequence[Animal], actor_id: int | None
) -> tuple[dict[int, list[Episode]], set[int]]:
    """Reconcile these goats' rows to the replay (see the module docstring).
    Returns every goat's episodes and the goats whose rows changed. The
    statements do not grow with the goats while nothing changes. A goat another
    request holds is written by the next settle (IR36: a new row waits for
    whoever holds her)."""
    from .quarantine_steps import free_goats

    if not animals:
        return {}, set()
    episodes = await episodes_of(db, farm_id, animals)
    rows: dict[int, list[BrucellosisInvestigation]] = defaultdict(list)
    for row in (
        await db.execute(
            select(BrucellosisInvestigation)
            .where(
                BrucellosisInvestigation.farm_id == farm_id,
                BrucellosisInvestigation.animal_id.in_(sorted(episodes)),
                BrucellosisInvestigation.voided_at.is_(None),
            )
            .order_by(BrucellosisInvestigation.started_on, BrucellosisInvestigation.id)
        )
    ).scalars():
        rows[row.animal_id].append(row)
    differs = {animal.id for animal in animals if not _agree(rows[animal.id], episodes[animal.id])}
    changed = await free_goats(db, farm_id, differs) if differs else set()
    for animal in sorted(animals, key=lambda goat: goat.id):
        if animal.id in changed:
            await _write_case(db, animal, rows[animal.id], episodes[animal.id], actor_id)
    return episodes, changed


async def _write_case(
    db: AsyncSession,
    animal: Animal,
    rows: Sequence[BrucellosisInvestigation],
    episodes: Sequence[Episode],
    actor_id: int | None,
) -> None:
    now = utcnow()
    replaced_open: list[int] = []
    inserts: list[Episode] = []
    open_row: BrucellosisInvestigation | None = None
    used: set[int] = set()
    for episode in episodes:
        match = next((row for row in rows if row.id not in used and _matches(row, episode)), None)
        if match is None:
            inserts.append(episode)
            continue
        used.add(match.id)
        if (match.status, match.closed_on, match.closed_by_result_id) == (
            episode.status,
            episode.closed_on,
            episode.closed_by_result_id,
        ):
            open_row = match if episode.is_open else open_row
        elif match.status == INVESTIGATION_OPEN and not episode.is_open:
            match.status = episode.status
            match.closed_on = episode.closed_on
            match.closed_by_result_id = episode.closed_by_result_id
        else:
            _void(match, actor_id, now)
            if match.status == INVESTIGATION_OPEN:
                replaced_open.append(match.id)
            inserts.append(episode)
    for row in rows:
        if row.id in used:
            continue
        if row.status == INVESTIGATION_OPEN:
            replaced_open.append(row.id)
        _void(row, actor_id, now)
    await db.flush()
    batch_id = (
        animal.purchase_batch_id if animal.current_bucket == Bucket.QUARANTINE.value else None
    )
    for episode in inserts:
        made = BrucellosisInvestigation(
            farm_id=animal.farm_id,
            animal_id=animal.id,
            kind=episode.kind,
            purchase_batch_id=batch_id,
            started_on=episode.start,
            status=episode.status,
            closed_on=episode.closed_on,
            closed_by_result_id=episode.closed_by_result_id,
            source_result_id=episode.source_result_id,
            source_finding_id=episode.source_finding_id,
            started_by_id=actor_id,
        )
        db.add(made)
        await db.flush()
        open_row = made if episode.is_open else open_row
    if open_row is not None and replaced_open:
        # The episode continues on a new row: its duties follow it.
        for task in (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == animal.farm_id,
                    Task.status != TaskStatus.SKIPPED.value,
                    Task.title_args["investigation_id"].as_integer().in_(replaced_open),
                )
                .order_by(Task.id)
                .with_for_update(skip_locked=True)
            )
        ).scalars():
            task.title_args = {**(task.title_args or {}), "investigation_id": open_row.id}
        await db.flush()


def _void(row: BrucellosisInvestigation, actor_id: int | None, now: object) -> None:
    row.voided_at = now  # type: ignore[assignment]
    row.voided_by_id = actor_id
    row.void_reason = CASE_VOID_REASON


def positives(episodes: Mapping[int, Sequence[Episode]]) -> dict[int, Episode]:
    """{goat: her episode that closed positive}."""
    return {
        animal_id: episode
        for animal_id, own in episodes.items()
        for episode in own
        if episode.status == CLOSED_POSITIVE
    }


__all__ = [
    "CASE_VOID_REASON",
    "CaseAsk",
    "CaseEvidence",
    "Episode",
    "Serology",
    "case_episodes",
    "clears_beside_a_confirmed_case",
    "episodes_of",
    "is_reactor_case",
    "judge_serum",
    "next_ask",
    "positives",
    "replay",
    "settle_cases",
]
