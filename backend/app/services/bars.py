"""Breeding bars and brucellosis investigations (quarantine-v2 round B).

R72: a durable bar row (models/quarantine_results.AnimalBreedingBar) refuses a
service record, a joining and a BREEDING move, keeps the goat on the cull
list, and is never cleared by a conception (``cull_candidate`` resets never
touch it). Slaughter-only bars (brucellosis or Johne's positive, a Johne's
reactor, a CCPP carrier) also refuse a live sale: such a goat leaves only as
CULLED to a licensed slaughterhouse (or as the DVO directs) with a reference,
or DEAD (put down), never while pregnant or with a kid under 3 months unless
put down on the vet's or VO's order (R40 (3), R45 (1), I15).

R40, R43: one OPEN brucellosis investigation per goat (an RBPT reactor, a
swollen testicle at arrival; abortions and stillbirths join in round E),
replayed from her live evidence by services/brucellosis_case. While it is
open she is not bred (R72 (3); round E adds the owner's acknowledgement).

Every round-B bar is derived from the live evidence (IR2):
``settle_disease_bars`` places BRUCELLOSIS_POSITIVE from her case's positive
close, JOHNES_POSITIVE from her earliest live positive PCR on her own dung and
JOHNES_REACTOR from a live retest pair (PCR negative, ELISA positive:
services/test_evidence.johnes_state, from the samples alone, so a purged duty
changes no bar, IR33); services/quarantine_counts places EGGS_AFTER_REDRENCH
from her count story. One live bar per reason: re-sourced when its result is
voided and another supports it, voided when nothing does. Slaughter is lawful
only by ``slaughter_lawful_refusal`` (PCA (Slaughter House) Rules 2001
r. 3(2)). Who may be bred, sold, culled or released is services/exits' one
table.

Kids (MEAT_ONLY_LITTER; repair 4, derived per kid by ``_litter_sources``): a
kid is raised for meat, never bred, while

* its dam carries a live Johne's bar, positive or unconfirmed reactor,
  wherever it was born since her purchase (OD-19 parts 5 and 6: 'her kids are
  raised for meat'; part 7 for a positive in the herd);
* its dam carries another slaughter-only bar and it was born in the ward (R34
  (4): 'a kid of a slaughter-only dam');
* it was born in the ward and shared it with a confirmed Johne's positive
  before she left (OD-19 part 5: 'kids born in the ward before the positive
  goat left', the row's own words for kids exposed to her; R45 (4)): a
  pen-mate's kid too.

Whether a kid was born in the ward is read from the pens on its own birth
date (``ward_stays``), so a dam's corrected pen move, or a kidding entered
after she left, changes nothing. A result, its void (``settle_disease_bars``) and a
kidding (``settle_litter_bars``) settle the kids they touch.

Every reader filters voided rows (I9).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from sqlalchemy import exists, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    Animal,
    AnimalBreedingBar,
    AnimalStatus,
    AnimalTestResult,
    AnimalTestSample,
    BreedingOutcome,
    BreedingRecord,
    BrucellosisInvestigation,
    Bucket,
    BucketMove,
    KiddingRecord,
)
from ..models.quarantine_results import (
    BAR_BRUCELLOSIS_POSITIVE,
    BAR_EGGS_AFTER_REDRENCH,
    BAR_JOHNES_POSITIVE,
    BAR_JOHNES_REACTOR,
    BAR_MEAT_ONLY_LITTER,
    INVESTIGATION_OPEN,
    NEGATIVE,
    SLAUGHTER_ONLY_BARS,
    TEST_RBPT,
)
from ..utils import add_months, utcnow
from .test_evidence import SampleFact, johnes_state

if TYPE_CHECKING:
    from .brucellosis_case import Episode

# R40 (3), R45 (1): slaughter is lawful only for a goat not pregnant and with
# no kid under 3 months (PCA (Slaughter House) Rules 2001, r. 3(2)).
SLAUGHTER_KID_MIN_AGE_MONTHS = 3
BAR_VOID_REASON = "The result that set it was corrected"


class BreedingBarredError(ValueError):
    """A barred goat (a bar, or an open brucellosis investigation, or a kept
    sire with no negative brucellosis test on file) was named for breeding.
    ``bar`` is the reason code; ``tag`` her ear tag."""

    def __init__(self, tag: str, bar: str) -> None:
        super().__init__(f"{tag} is barred from breeding ({bar})")
        self.tag = tag
        self.bar = bar


@dataclass(frozen=True)
class BarFact:
    animal_id: int
    reason: str
    slaughter_only: bool
    placed_on: date


def live_bar_clause(animal_id: Any) -> ColumnElement[bool]:
    """SQL: the goat (correlated ``animal_id``) carries a live bar."""
    return exists().where(
        AnimalBreedingBar.animal_id == animal_id,
        AnimalBreedingBar.voided_at.is_(None),
    )


def open_investigation_clause(animal_id: Any) -> ColumnElement[bool]:
    """SQL: the goat (correlated) has an OPEN brucellosis investigation."""
    return exists().where(
        BrucellosisInvestigation.animal_id == animal_id,
        BrucellosisInvestigation.status == INVESTIGATION_OPEN,
        BrucellosisInvestigation.voided_at.is_(None),
    )


def slaughter_only_clause(animal_id: Any) -> ColumnElement[bool]:
    """SQL: the goat (correlated) carries a live slaughter-only bar: never
    sold live (R40 (3), R45 (1))."""
    return exists().where(
        AnimalBreedingBar.animal_id == animal_id,
        AnimalBreedingBar.slaughter_only.is_(True),
        AnimalBreedingBar.voided_at.is_(None),
    )


def brucellosis_negative_clause(farm_id: Any, animal_id: Any, since: Any) -> ColumnElement[bool]:
    """SQL: the goat is brucellosis negative by the register's day-45 row,
    'brucellosis negative (or RBPT+ with iELISA negative twice 30+ days
    apart)': a live NEGATIVE RBPT sampled on or after ``since``, or (repair 4)
    a case of hers started since that closed NEGATIVE (R40 (2); a later
    reaction opens a new case, which refuses her on its own). The per-animal
    answer (``brucellosis_negative_since``) and the exit rule's clause
    (services/exits.untested_clause) are both this one rule."""
    screened = (
        select(AnimalTestResult.id)
        .join(
            AnimalTestSample,
            (AnimalTestSample.farm_id == AnimalTestResult.farm_id)
            & (AnimalTestSample.id == AnimalTestResult.sample_id),
        )
        .where(
            AnimalTestSample.farm_id == farm_id,
            AnimalTestSample.animal_id == animal_id,
            AnimalTestSample.sampled_on >= since,
            AnimalTestSample.voided_at.is_(None),
            AnimalTestResult.test == TEST_RBPT,
            AnimalTestResult.result == NEGATIVE,
            AnimalTestResult.voided_at.is_(None),
        )
        .correlate(Animal)
        .exists()
    )
    cleared = (
        select(BrucellosisInvestigation.id)
        .where(
            BrucellosisInvestigation.farm_id == farm_id,
            BrucellosisInvestigation.animal_id == animal_id,
            BrucellosisInvestigation.started_on >= since,
            BrucellosisInvestigation.status == NEGATIVE,
            BrucellosisInvestigation.voided_at.is_(None),
        )
        .correlate(Animal)
        .exists()
    )
    return or_(screened, cleared)


async def live_bars(
    db: AsyncSession, farm_id: int, animal_ids: Iterable[int]
) -> dict[int, list[BarFact]]:
    """The live bars of these goats, by goat, oldest first."""
    ids = sorted(set(animal_ids))
    found: dict[int, list[BarFact]] = {}
    if not ids:
        return found
    for animal_id, reason, slaughter, placed in (
        await db.execute(
            select(
                AnimalBreedingBar.animal_id,
                AnimalBreedingBar.reason,
                AnimalBreedingBar.slaughter_only,
                AnimalBreedingBar.placed_on,
            )
            .where(
                AnimalBreedingBar.farm_id == farm_id,
                AnimalBreedingBar.animal_id.in_(ids),
                AnimalBreedingBar.voided_at.is_(None),
            )
            .order_by(AnimalBreedingBar.animal_id, AnimalBreedingBar.id)
        )
    ).all():
        found.setdefault(int(animal_id), []).append(
            BarFact(int(animal_id), str(reason), bool(slaughter), placed)
        )
    return found


async def place_bar(
    db: AsyncSession,
    animal: Animal,
    reason: str,
    *,
    placed_on: date,
    source_result_id: int | None = None,
    source_animal_id: int | None = None,
    placed_by_id: int | None = None,
    note: str | None = None,
) -> AnimalBreedingBar | None:
    """Place one bar (None when the goat already carries a live bar of this
    reason: a bar is never doubled)."""
    existing = (
        await db.execute(
            select(AnimalBreedingBar.id).where(
                AnimalBreedingBar.farm_id == animal.farm_id,
                AnimalBreedingBar.animal_id == animal.id,
                AnimalBreedingBar.reason == reason,
                AnimalBreedingBar.voided_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return None
    bar = AnimalBreedingBar(
        farm_id=animal.farm_id,
        animal_id=animal.id,
        reason=reason,
        slaughter_only=reason in SLAUGHTER_ONLY_BARS,
        placed_on=placed_on,
        source_result_id=source_result_id,
        source_animal_id=source_animal_id,
        placed_by_id=placed_by_id,
        note=note,
    )
    try:
        # A kid's bar can be asked by two goats' results at once (repair 4):
        # the live-bar index keeps the first, never a failed request.
        async with db.begin_nested():
            db.add(bar)
            await db.flush()
    except IntegrityError as exc:
        if "uq_animal_breeding_bars_live" not in str(exc.orig):
            raise
        return None
    return bar


# ---------------------------------------------------------------------------
# Repair 1 (IR2, D3): the round-B bars are derived from the live evidence
# ---------------------------------------------------------------------------
DISEASE_BARS: tuple[str, ...] = (
    BAR_BRUCELLOSIS_POSITIVE,
    BAR_JOHNES_POSITIVE,
    BAR_JOHNES_REACTOR,
)
_BAR_NOTES = {
    BAR_BRUCELLOSIS_POSITIVE: "Brucellosis confirmed: never released or sold live",
    BAR_JOHNES_POSITIVE: "Johne's confirmed: never released or sold live",
    BAR_JOHNES_REACTOR: "Johne's unconfirmed reactor: never bred; slaughter only",
    BAR_EGGS_AFTER_REDRENCH: "Worm eggs on her count after the re-drench: meat only, never bred",
}
_LITTER_NOTES = {
    True: "Born to a goat kept for slaughter only: meat only, never bred",
    False: "Born in the quarantine ward with a Johne's positive there: meat only, never bred",
}
# OD-19 parts 5 to 7: a Johne's dam's kids are raised for meat wherever born.
_JOHNES_BARS: frozenset[str] = frozenset({BAR_JOHNES_POSITIVE, BAR_JOHNES_REACTOR})


async def _result_day(db: AsyncSession, result_id: int) -> date:
    from ..models import AnimalTestResult

    return (await db.get_one(AnimalTestResult, result_id)).resulted_on


async def reconcile_bar(
    db: AsyncSession,
    animal: Animal,
    reason: str,
    source_result_id: int | None,
    *,
    actor_id: int | None,
) -> bool:
    """One live bar per goat and reason, sourced from a live result: placed
    when missing (on its result's day), re-sourced (void and place again) when
    its source changed, voided when nothing supports it. A bar with no source
    result (placed outside round B's results) is never touched. True when it
    changed."""
    live = (
        await db.execute(
            select(AnimalBreedingBar)
            .where(
                AnimalBreedingBar.farm_id == animal.farm_id,
                AnimalBreedingBar.animal_id == animal.id,
                AnimalBreedingBar.reason == reason,
                AnimalBreedingBar.voided_at.is_(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if live is not None and live.source_result_id is None:
        return False
    if live is not None and live.source_result_id == source_result_id:
        return False
    if live is None and source_result_id is None:
        return False
    if live is not None:
        live.voided_at = utcnow()
        live.voided_by_id = actor_id
        live.void_reason = BAR_VOID_REASON
        await db.flush()
    if source_result_id is None:
        return True
    await place_bar(
        db,
        animal,
        reason,
        placed_on=await _result_day(db, source_result_id),
        source_result_id=source_result_id,
        placed_by_id=actor_id,
        note=_BAR_NOTES.get(reason),
    )
    return True


async def live_bar_sources(
    db: AsyncSession, farm_id: int, animal_ids: Iterable[int], reasons: Sequence[str]
) -> dict[tuple[int, str], int | None]:
    """{(goat, reason): the result a live bar of hers rests on}, in one
    statement."""
    return {
        (int(animal_id), str(reason)): source
        for animal_id, reason, source in (
            await db.execute(
                select(
                    AnimalBreedingBar.animal_id,
                    AnimalBreedingBar.reason,
                    AnimalBreedingBar.source_result_id,
                ).where(
                    AnimalBreedingBar.farm_id == farm_id,
                    AnimalBreedingBar.animal_id.in_(sorted(set(animal_ids)) or [0]),
                    AnimalBreedingBar.reason.in_(list(reasons)),
                    AnimalBreedingBar.voided_at.is_(None),
                )
            )
        ).all()
    }


async def settle_disease_bars(
    db: AsyncSession,
    farm_id: int,
    animals: Sequence[Animal],
    *,
    episodes: Mapping[int, Sequence[Episode]],
    samples: Mapping[int, Sequence[SampleFact]],
    actor_id: int | None,
    every_kid: bool = False,
) -> set[int]:
    """Derive these goats' brucellosis and Johne's bars from their live
    evidence (IR2), and the bar of every kid a change touches (``every_kid``: a
    sweep, which also writes the kid's bar a write could not). The statements
    do not grow with the goats while nothing changes. Returns the goats, kids
    included, whose bars changed. A goat another request holds is written by the
    next settle (IR36)."""
    from .quarantine_steps import free_goats

    if not animals:
        return set()
    standing = await live_bar_sources(db, farm_id, [goat.id for goat in animals], DISEASE_BARS)
    owed: dict[int, dict[str, int | None]] = {}
    for animal in animals:
        positive = next(
            (
                episode.closed_by_result_id
                for episode in episodes.get(animal.id, ())
                if episode.status == "POSITIVE"
            ),
            None,
        )
        johnes = johnes_state(samples.get(animal.id, ()))
        wanted = {
            BAR_BRUCELLOSIS_POSITIVE: positive,
            BAR_JOHNES_POSITIVE: johnes.positive,
            BAR_JOHNES_REACTOR: johnes.reactor if johnes.positive is None else None,
        }
        differs = {
            reason: result_id
            for reason, result_id in wanted.items()
            if standing.get((animal.id, reason)) != result_id
        }
        if differs:
            owed[animal.id] = differs
    free = await free_goats(db, farm_id, owed) if owed else set()
    changed: set[int] = set()
    for animal in sorted(animals, key=lambda goat: goat.id):
        if animal.id not in free:
            continue
        for reason, result_id in owed[animal.id].items():
            if await reconcile_bar(db, animal, reason, result_id, actor_id=actor_id):
                changed.add(animal.id)
    touched = [goat for goat in animals if every_kid or goat.id in changed]
    if touched:
        changed |= await _settle_kids(db, farm_id, touched, actor_id)
    if changed:
        await db.flush()
    return changed


@dataclass(frozen=True)
class WardStay:
    """A goat's stay in the quarantine ward, by day: from ``start`` to the
    day she left (``end``; None: still there)."""

    start: date
    end: date | None

    def meets(self, other: WardStay) -> bool:
        """The two stays share a day (the day one leaves included)."""
        return self.start <= (other.end or date.max) and other.start <= (self.end or date.max)


def last_shared_day(mine: Sequence[WardStay], hers: Sequence[WardStay]) -> tuple[bool, date | None]:
    """(they share the shed now, the last day they shared it)."""
    last: date | None = None
    for own in mine:
        for other in hers:
            if not own.meets(other):
                continue
            ends = [stay.end for stay in (own, other) if stay.end is not None]
            if not ends:
                return True, None
            last = max(min(ends), last or date.min)
    return False, last


async def ward_stays(
    db: AsyncSession, farm_id: int, animals: Sequence[Animal]
) -> dict[int, list[WardStay]]:
    """Each goat's stays in the quarantine ward, oldest first, from her pen
    moves (each by its business day: a move out and straight back the same day
    leaves two stays that meet) and the day she left the herd. A stay ends only
    with a move out of the ward itself: a kidding entered late is a move from
    her later pen, dated back to the birth."""
    by_id = {animal.id: animal for animal in animals}
    moves: dict[int, list[tuple[date, str | None, str]]] = defaultdict(list)
    if by_id:
        for animal_id, on, left, entered in (
            await db.execute(
                select(
                    BucketMove.animal_id,
                    BucketMove.effective_date,
                    BucketMove.from_bucket,
                    BucketMove.to_bucket,
                )
                .where(BucketMove.farm_id == farm_id, BucketMove.animal_id.in_(sorted(by_id)))
                .order_by(
                    BucketMove.animal_id,
                    BucketMove.effective_date,
                    BucketMove.moved_at,
                    BucketMove.id,
                )
            )
        ).all():
            moves[int(animal_id)].append((on, left, entered))
    ward = Bucket.QUARANTINE.value
    stays: dict[int, list[WardStay]] = {}
    for animal_id, animal in by_id.items():
        arrived = animal.purchase_date or animal.date_of_birth or date.min
        own = moves.get(animal_id, [])
        since: date | None = None
        if (own[0][1] if own else animal.current_bucket) == ward:
            since = arrived
        found: list[WardStay] = []
        for on, left, entered in own:
            if entered == ward:
                since = since if since is not None else on
            elif left == ward and since is not None:
                found.append(WardStay(since, max(on, since)))
                since = None
        if since is not None:
            gone = animal.status_date if animal.status != AnimalStatus.ACTIVE.value else None
            found.append(WardStay(since, max(gone, since) if gone is not None else None))
        stays[animal_id] = found
    return stays


@dataclass(frozen=True)
class _SourceBar:
    """A live bar of a dam or of a goat of the ward that a kid's bar follows."""

    animal_id: int
    reason: str
    result_id: int | None
    placed_on: date


def _birth_stay(kid: Animal, stays: dict[int, list[WardStay]]) -> WardStay | None:
    """The kid's own stay in the ward from its birth there, or None: placed
    there at birth, or its dam was there that day (a kidding entered after she
    left places the kid in her new pen; the day she left is no birth in the
    ward unless the kid was placed there)."""
    born = kid.date_of_birth
    if born is None:
        return None
    for stay in stays.get(kid.id, []):
        if stay.start == born:
            return stay
    for stay in stays.get(kid.dam_id or 0, []):
        if stay.start <= born and (stay.end is None or born < stay.end):
            return WardStay(born, stay.end)
    return None


def _litter_sources(
    kid: Animal,
    dam: Animal | None,
    dam_bars: Sequence[_SourceBar],
    positives: Sequence[_SourceBar],
    stays: dict[int, list[WardStay]],
) -> list[_SourceBar]:
    """Every live bar that keeps this kid for meat (see the module
    docstring), its own dam's first."""
    born = kid.date_of_birth
    if born is None:
        return []
    there = _birth_stay(kid, stays)
    found: list[_SourceBar] = []
    if dam is not None and (dam.purchase_date is None or born >= dam.purchase_date):
        found.extend(bar for bar in dam_bars if bar.reason in _JOHNES_BARS or there is not None)
    if there is not None:
        found.extend(
            bar
            for bar in positives
            if bar.animal_id != kid.dam_id
            and any(there.meets(stay) for stay in stays.get(bar.animal_id, []))
        )
    return found


async def _source_bars(db: AsyncSession, *where: ColumnElement[bool]) -> list[_SourceBar]:
    return [
        _SourceBar(int(animal_id), str(reason), result_id, placed_on)
        for animal_id, reason, result_id, placed_on in (
            await db.execute(
                select(
                    AnimalBreedingBar.animal_id,
                    AnimalBreedingBar.reason,
                    AnimalBreedingBar.source_result_id,
                    AnimalBreedingBar.placed_on,
                )
                .where(*where, AnimalBreedingBar.voided_at.is_(None))
                .order_by(AnimalBreedingBar.id)
            )
        ).all()
    ]


async def _settle_litters(
    db: AsyncSession, farm_id: int, kid_ids: Iterable[int], actor_id: int | None
) -> set[int]:
    """Settle these kids' MEAT_ONLY_LITTER from the bars standing now, in id
    order: placed from the result's day or the kid's own birth, whichever is
    later; kept while the goat and result it names still support it; moved to
    another that does, or voided, when they do not (IR2). A bar placed by hand
    (naming neither) is never touched, and a kid that left the herd gets no
    new one. A kid (or the goat her bar would name) that another request holds
    is left as it is: the next sweep writes hers (IR36). Returns the kids whose
    bar changed."""
    from .quarantine_steps import free_goats

    ids = sorted(set(kid_ids))
    if not ids:
        return set()
    kids = list(
        (
            await db.execute(
                select(Animal)
                .where(Animal.farm_id == farm_id, Animal.id.in_(ids))
                .order_by(Animal.id)
            )
        ).scalars()
    )
    live = {
        bar.animal_id: bar
        for bar in (
            await db.execute(
                select(AnimalBreedingBar)
                .where(
                    AnimalBreedingBar.farm_id == farm_id,
                    AnimalBreedingBar.animal_id.in_(ids),
                    AnimalBreedingBar.reason == BAR_MEAT_ONLY_LITTER,
                    AnimalBreedingBar.voided_at.is_(None),
                )
                .order_by(AnimalBreedingBar.animal_id)
                .with_for_update()
            )
        ).scalars()
    }
    dam_ids = sorted({kid.dam_id for kid in kids if kid.dam_id is not None})
    dam_bars: dict[int, list[_SourceBar]] = defaultdict(list)
    for bar in await _source_bars(
        db,
        AnimalBreedingBar.farm_id == farm_id,
        AnimalBreedingBar.animal_id.in_(dam_ids),
        AnimalBreedingBar.slaughter_only.is_(True),
    ):
        dam_bars[bar.animal_id].append(bar)
    positives = await _source_bars(
        db,
        AnimalBreedingBar.farm_id == farm_id,
        AnimalBreedingBar.reason == BAR_JOHNES_POSITIVE,
    )
    if not live and not dam_bars and not positives:
        return set()
    others = {
        goat.id: goat
        for goat in (
            await db.execute(
                select(Animal).where(
                    Animal.farm_id == farm_id,
                    Animal.id.in_({*dam_ids, *(bar.animal_id for bar in positives)}),
                )
            )
        ).scalars()
    }
    stays = await ward_stays(db, farm_id, [*kids, *others.values()])
    owed: list[tuple[Animal, list[_SourceBar]]] = []
    for kid in kids:
        sources = _litter_sources(
            kid, others.get(kid.dam_id or 0), dam_bars.get(kid.dam_id or 0, []), positives, stays
        )
        standing = live.get(kid.id)
        if standing is not None:
            named = (standing.source_animal_id, standing.source_result_id)
            if named == (None, None) or any(
                (bar.animal_id, bar.result_id) == named for bar in sources
            ):
                continue
        elif not sources or kid.status != AnimalStatus.ACTIVE.value:
            continue
        owed.append((kid, sources))
    if not owed:
        return set()
    changed: set[int] = set()
    free = await free_goats(
        db,
        farm_id,
        {
            goat
            for kid, sources in owed
            for goat in (kid.id, *(bar.animal_id for bar in sources[:1]))
        },
    )
    for kid, sources in owed:
        if sources and not {kid.id, sources[0].animal_id} <= free:
            continue
        changed.add(kid.id)
        standing = live.get(kid.id)
        if standing is not None:
            standing.voided_at = utcnow()
            standing.voided_by_id = actor_id
            standing.void_reason = BAR_VOID_REASON
            await db.flush()
        if sources:
            chosen = sources[0]
            await place_bar(
                db,
                kid,
                BAR_MEAT_ONLY_LITTER,
                placed_on=max(chosen.placed_on, kid.date_of_birth or chosen.placed_on),
                source_result_id=chosen.result_id,
                source_animal_id=chosen.animal_id,
                placed_by_id=actor_id,
                note=_LITTER_NOTES[chosen.animal_id == kid.dam_id],
            )
    await db.flush()
    return changed


async def settle_litter_bars(db: AsyncSession, dam: Animal, actor_id: int | None) -> None:
    """R34 (4), R45 (4): settle every kid of hers when a kidding of hers is
    recorded, on the day or late, wherever she is now
    (services/kidding.record_kidding)."""
    await _settle_litters(db, dam.farm_id, await _kids_of(db, dam.farm_id, [dam.id]), actor_id)


async def _kids_of(db: AsyncSession, farm_id: int, dam_ids: Sequence[int]) -> list[int]:
    return [
        int(kid)
        for kid in (
            await db.execute(
                select(Animal.id).where(
                    Animal.farm_id == farm_id,
                    Animal.dam_id.in_(list(dam_ids)),
                    Animal.date_of_birth.is_not(None),
                )
            )
        ).scalars()
    ]


async def _settle_kids(
    db: AsyncSession, farm_id: int, goats: Sequence[Animal], actor_id: int | None
) -> set[int]:
    """The kids the bars of these goats touch, in a fixed number of statements:
    their own; those whose bar names one of them; and, for a confirmed Johne's
    positive, every bought doe's kid that may have shared the ward with her.
    Returns the kids whose bar changed."""
    ids = sorted(goat.id for goat in goats)
    touched = set(await _kids_of(db, farm_id, ids))
    touched |= set(
        (
            await db.execute(
                select(AnimalBreedingBar.animal_id).where(
                    AnimalBreedingBar.farm_id == farm_id,
                    AnimalBreedingBar.source_animal_id.in_(ids),
                    AnimalBreedingBar.reason == BAR_MEAT_ONLY_LITTER,
                    AnimalBreedingBar.voided_at.is_(None),
                )
            )
        ).scalars()
    )
    positive = {
        bar.animal_id
        for bar in await _source_bars(
            db,
            AnimalBreedingBar.farm_id == farm_id,
            AnimalBreedingBar.animal_id.in_(ids),
            AnimalBreedingBar.reason == BAR_JOHNES_POSITIVE,
        )
    }
    there = (
        await ward_stays(db, farm_id, [goat for goat in goats if goat.id in positive])
        if positive
        else {}
    )
    spells = [stay for own in there.values() for stay in own]
    if spells:
        # Only a bought doe kids in the ward (breeding-01), after her purchase.
        dam = aliased(Animal)
        last = max(stay.end or date.max for stay in spells)
        touched |= set(
            (
                await db.execute(
                    select(Animal.id)
                    .join(dam, (dam.farm_id == Animal.farm_id) & (dam.id == Animal.dam_id))
                    .where(
                        Animal.farm_id == farm_id,
                        Animal.status == AnimalStatus.ACTIVE.value,
                        Animal.date_of_birth >= dam.purchase_date,
                        Animal.date_of_birth <= last,
                        dam.purchase_batch_id.is_not(None),
                    )
                )
            ).scalars()
        )
    return await _settle_litters(db, farm_id, touched, actor_id)


async def breeding_refusal(
    db: AsyncSession, animal: Animal, *, bars_only: bool = False
) -> str | None:
    """Why this goat may not be bred, joined or moved into BREEDING: the one
    exit rule's answer (services/exits)."""
    from .exits import breeding_problem

    return await breeding_problem(db, animal, bars_only=bars_only)


async def require_breedable(
    db: AsyncSession, animals: Sequence[Animal], *, bars_only: bool = False
) -> None:
    """Raise BreedingBarredError for the goat of ``animals`` that may not be
    bred (services/exits): one that is barred or has an open case before one
    that only waits for a test, else the first."""
    from .exits import MISSING_TEST_CODES, breeding_problems

    if not animals:
        return
    problems = await breeding_problems(db, animals[0].farm_id, animals, bars_only=bars_only)
    refused = [animal for animal in animals if animal.id in problems]
    if refused:
        named = min(refused, key=lambda animal: problems[animal.id] in MISSING_TEST_CODES)
        raise BreedingBarredError(named.tag_number, problems[named.id])


async def slaughter_only(db: AsyncSession, animal: Animal) -> str | None:
    """The slaughter-only bar's reason this goat carries, or None."""
    for bar in (await live_bars(db, animal.farm_id, [animal.id])).get(animal.id, []):
        if bar.slaughter_only:
            return bar.reason
    return None


async def slaughter_lawful_refusal(
    db: AsyncSession, animal: Animal, on: date, *, certified: bool = False
) -> str | None:
    """Why slaughter (or a meat sale) is not lawful for her on ``on`` (PCA
    (Slaughter House) Rules 2001 r. 3(2) (i)-(iv); repair 1, IR13), or None.

    Known facts refuse whatever the reference:

    * PREGNANT: an open service (pending or confirmed: a mated doe counts as
      pregnant until the service ends), a live PREGNANT scan not followed by a
      live OPEN scan, a kidding or a loss, or the arrival check's visibly-late-
      pregnant look while nothing ended it (services/quarantine_pregnancy: the
      vet's referenced 'she is not late' does);
    * KID_UNDER_3_MONTHS: an ACTIVE kid of hers born after ``on`` - 3 months,
      or the live arrival check's nursing count until 3 months after it;
    * OWN_AGE_UNDER_3_MONTHS: her birth date or her own recorded age puts her
      under 3 months on ``on`` (r. 3(2)(iii): no animal under three months).

    Unknown facts need the vet's certificate (``certified``: the exit's
    removal_reference, r. 3(2)(iv)):

    * POSSIBLY_PREGNANT: the one possible-pregnancy rule
      (vaccine_deferrals.possibly_pregnant) finds she may be in kid;
    * AGE_UNKNOWN: no birth date and no own recorded age."""
    from ..models import QuarantineGoatCheck, QuarantineInspection
    from ..models.quarantine_results import (
        INSPECTION_ARRIVAL,
        OPEN,
        PREGNANT,
        TEST_PREGNANCY_SCAN,
    )
    from .quarantine_pregnancy import late_pregnant_looks
    from .quarantine_steps import quarantine_dob

    cutoff = add_months(on, -SLAUGHTER_KID_MIN_AGE_MONTHS)
    if animal.sex == "F":
        open_service = (
            await db.execute(
                select(BreedingRecord.id)
                .where(
                    BreedingRecord.farm_id == animal.farm_id,
                    BreedingRecord.doe_id == animal.id,
                    BreedingRecord.outcome.in_(
                        [BreedingOutcome.PENDING.value, BreedingOutcome.CONFIRMED_PREGNANT.value]
                    ),
                    ~select(KiddingRecord.id)
                    .where(
                        KiddingRecord.farm_id == animal.farm_id,
                        KiddingRecord.breeding_record_id == BreedingRecord.id,
                    )
                    .exists(),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if open_service is not None:
            return "PREGNANT"
        arrival = (
            await db.execute(
                select(QuarantineInspection.inspected_on, QuarantineGoatCheck.nursing_count)
                .join(
                    QuarantineGoatCheck,
                    (QuarantineGoatCheck.farm_id == QuarantineInspection.farm_id)
                    & (QuarantineGoatCheck.inspection_id == QuarantineInspection.id),
                )
                .where(
                    QuarantineInspection.farm_id == animal.farm_id,
                    QuarantineInspection.kind == INSPECTION_ARRIVAL,
                    QuarantineInspection.voided_at.is_(None),
                    QuarantineGoatCheck.animal_id == animal.id,
                )
                .order_by(QuarantineInspection.inspected_on.desc())
                .limit(1)
            )
        ).first()
        look = (await late_pregnant_looks(db, animal.farm_id, [animal.id])).get(animal.id)
        if (
            look is not None
            and not look.wrong
            and look.on <= on
            and (look.ended_on is None or on < look.ended_on)
        ):
            return "PREGNANT"
        scans = await _scan_days(db, animal, TEST_PREGNANCY_SCAN)
        ended = await _pregnancy_ends(db, animal)
        for since in [day for day, result in scans if result == PREGNANT]:
            if since > on:
                continue
            closed = any(since < day <= on and result == OPEN for day, result in scans) or any(
                since <= day <= on for day in ended
            )
            if not closed:
                return "PREGNANT"
        young = (
            await db.execute(
                select(Animal.id)
                .where(
                    Animal.farm_id == animal.farm_id,
                    Animal.dam_id == animal.id,
                    Animal.status == AnimalStatus.ACTIVE.value,
                    Animal.date_of_birth.is_not(None),
                    Animal.date_of_birth > cutoff,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if young is not None:
            return "KID_UNDER_3_MONTHS"
        if (
            arrival is not None
            and (arrival[1] or 0) > 0
            and on < add_months(arrival[0], SLAUGHTER_KID_MIN_AGE_MONTHS)
        ):
            return "KID_UNDER_3_MONTHS"
    dob = quarantine_dob(animal)
    if dob is not None and dob > cutoff:
        return "OWN_AGE_UNDER_3_MONTHS"
    if certified:
        return None
    if animal.sex == "F" and await _possibly_pregnant(db, animal, on):
        return "POSSIBLY_PREGNANT"
    if dob is None:
        return "AGE_UNKNOWN"
    return None


async def _scan_days(db: AsyncSession, animal: Animal, test: str) -> list[tuple[date, str]]:
    """Her live scan results: (sampled_on, result), oldest first."""
    from ..models import AnimalTestResult, AnimalTestSample

    return [
        (day, str(result))
        for day, result in (
            await db.execute(
                select(AnimalTestSample.sampled_on, AnimalTestResult.result)
                .join(
                    AnimalTestResult,
                    (AnimalTestResult.farm_id == AnimalTestSample.farm_id)
                    & (AnimalTestResult.sample_id == AnimalTestSample.id),
                )
                .where(
                    AnimalTestSample.farm_id == animal.farm_id,
                    AnimalTestSample.animal_id == animal.id,
                    AnimalTestResult.test == test,
                    AnimalTestSample.voided_at.is_(None),
                    AnimalTestResult.voided_at.is_(None),
                )
                .order_by(AnimalTestSample.sampled_on, AnimalTestResult.id)
            )
        ).all()
    ]


async def _pregnancy_ends(db: AsyncSession, animal: Animal) -> list[date]:
    """Her kiddings and recorded losses (each ends a pregnancy)."""
    kiddings = list(
        (
            await db.execute(
                select(KiddingRecord.date).where(
                    KiddingRecord.farm_id == animal.farm_id, KiddingRecord.doe_id == animal.id
                )
            )
        ).scalars()
    )
    losses = [
        day
        for day in (
            await db.execute(
                select(BreedingRecord.loss_date).where(
                    BreedingRecord.farm_id == animal.farm_id,
                    BreedingRecord.doe_id == animal.id,
                    BreedingRecord.loss_date.is_not(None),
                )
            )
        ).scalars()
        if day is not None
    ]
    return [*kiddings, *losses]


async def _possibly_pregnant(db: AsyncSession, animal: Animal, on: date) -> bool:
    """The one possible-pregnancy rule over her loaded facts on ``on``."""
    from .health_rounds import load_deferral_facts
    from .vaccine_deferrals import ListKind, possibly_pregnant

    facts = (
        await load_deferral_facts(
            db, animal.farm_id, [animal.id], [on], [None], today=on, kind=ListKind.BATCH
        )
    ).get(animal.id)
    return facts is not None and possibly_pregnant(facts, on) is not None


async def open_investigation(
    db: AsyncSession, farm_id: int, animal_id: int, *, lock: bool = False
) -> BrucellosisInvestigation | None:
    statement = (
        select(BrucellosisInvestigation)
        .where(
            BrucellosisInvestigation.farm_id == farm_id,
            BrucellosisInvestigation.animal_id == animal_id,
            BrucellosisInvestigation.status == INVESTIGATION_OPEN,
            BrucellosisInvestigation.voided_at.is_(None),
        )
        .limit(1)
    )
    if lock:
        statement = statement.with_for_update()
    return (await db.execute(statement)).scalar_one_or_none()


__all__ = [
    "BAR_VOID_REASON",
    "SLAUGHTER_KID_MIN_AGE_MONTHS",
    "BarFact",
    "BreedingBarredError",
    "WardStay",
    "breeding_refusal",
    "brucellosis_negative_clause",
    "last_shared_day",
    "live_bar_clause",
    "live_bar_sources",
    "live_bars",
    "open_investigation",
    "open_investigation_clause",
    "place_bar",
    "require_breedable",
    "settle_disease_bars",
    "settle_litter_bars",
    "slaughter_lawful_refusal",
    "slaughter_only",
    "slaughter_only_clause",
    "ward_stays",
]
