"""Who somebody left out of a quarantine treatment, for whoever gives its drug or
takes a goat back in (quarantine-v2 round B, repair 7; R58, R59, R61).

A leave-out is saved on the duty it was said on (``title_args.left_out``) and the
settle step honours it from that moment (services/quarantine_wants). But the drug
can also be given from a form no such duty opened: her own page, the pen's own
form, another duty's. ``standing_words`` tells such a form which of its goats
somebody left out of the same treatment, when and why; the batch page lists the
same words, and there a wrong one is taken back.

The last word about a goat stands (services/quarantine_wants.last_word) until she
is given such a dose all the same, a newer duty asks her again, or she comes to
the shed anew. One put off to a day stands until that day.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Animal, Task, TaskStatus
from ..models.helpers import left_out_for_good, treated_already
from .bars import ward_stays
from .quarantine_facts import HORIZON_DAYS, named_goats
from .quarantine_treatments import TREATMENT_EVIDENCE, TreatmentEvidence, dose_history
from .quarantine_wants import (
    TREATMENT_KEYS,
    LeftOut,
    counts_from_of,
    family,
    iso,
    last_word,
)


@dataclass(frozen=True)
class StandingWord:
    """The word that stands about one goat and one treatment (``said``). ``key`` and
    ``task_id``: the duty it was said on; ``asked_on``: the day an open duty asks
    about her again (the shed's repeat), if one does."""

    animal_id: int
    tag: str
    reason: str
    on: date
    again_on: date | None
    key: str
    task_id: int
    asked_on: date | None
    said: LeftOut


def _evidence(fam: str) -> TreatmentEvidence:
    return next(ev for key, ev in TREATMENT_EVIDENCE.items() if family(key, {}) == fam)


async def standing_words(
    db: AsyncSession,
    farm_id: int,
    goats: Sequence[Animal],
    *,
    day: date,
    gives: Collection[str] | None = None,
) -> list[StandingWord]:
    """The words that stand on ``day`` about these goats, by goat (``gives``: only
    those about a treatment one of these substances is given in)."""
    by_id = {goat.id: goat for goat in goats}
    keys = [
        key
        for key in sorted(TREATMENT_KEYS)
        if gives is None or set(TREATMENT_EVIDENCE[key].substances) & set(gives)
    ]
    if not by_id or not keys:
        return []
    duties = list(
        (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == farm_id,
                    Task.title_key.in_(keys),
                    Task.due_date >= day - timedelta(days=HORIZON_DAYS),
                    or_(
                        Task.title_args.has_key("left_out"),
                        Task.status == TaskStatus.PENDING.value,
                    ),
                )
                .order_by(Task.id)
            )
        ).scalars()
    )
    said: dict[tuple[str, int], list[LeftOut]] = defaultdict(list)
    asks: dict[tuple[str, int], list[Task]] = defaultdict(list)
    for task in duties:
        args, key = task.title_args or {}, task.title_key or ""
        fam = family(key, args)
        for item in args.get("left_out") or []:
            if isinstance(item, dict) and item.get("animal_id") in by_id:
                goat = int(item["animal_id"])
                said[(fam, goat)].append(
                    LeftOut(
                        task.id,
                        key,
                        iso(item.get("on")),
                        iso(item.get("again_on")),
                        frozenset(),
                        str(item.get("tag") or ""),
                        str(item.get("reason") or ""),
                        counts_from_of(key, args, goat),
                    )
                )
        if task.status == TaskStatus.PENDING.value:
            nobody = left_out_for_good(args) | treated_already(args)
            for goat in set(named_goats(task)) & set(by_id) - nobody:
                asks[(fam, goat)].append(task)
    about = [by_id[goat] for goat in sorted({goat for _fam, goat in said})]
    stays = await ward_stays(db, farm_id, about) if about else {}
    words: list[StandingWord] = []
    for (fam, goat), entries in sorted(said.items(), key=lambda item: (item[0][1], item[0][0])):
        word = last_word(entries)
        came = max((stay.start for stay in stays.get(goat, ())), default=date.min)
        if word is None or word.on is None or word.on < came:
            continue
        if word.again_on is not None and word.again_on <= day:
            continue
        later = [task for task in asks.get((fam, goat), ()) if task.id != word.task_id]
        if later and fam != "skin":
            # A new positive asks her course again: that word answered the old one.
            continue
        words.append(
            StandingWord(
                goat,
                by_id[goat].tag_number,
                word.reason,
                word.on,
                word.again_on,
                word.key,
                word.task_id,
                min((task.due_date for task in later), default=None),
                word,
            )
        )
    return await _not_treated_since(db, farm_id, words)


async def _not_treated_since(
    db: AsyncSession, farm_id: int, words: Sequence[StandingWord]
) -> list[StandingWord]:
    """Less the goats given that treatment all the same."""
    by_family: Mapping[str, list[StandingWord]] = defaultdict(list)
    for word in words:
        by_family[family(word.key, {})].append(word)
    treated: set[tuple[str, int]] = set()
    for fam, mine in by_family.items():
        evidence = _evidence(fam)
        good, lost = await dose_history(
            db,
            farm_id,
            [word.animal_id for word in mine],
            evidence.substances,
            since=min(word.on for word in mine),
        )
        for word in mine:
            days = [
                dose.day
                for dose in good.get(word.animal_id, ())
                if not evidence.injection or dose.route_class == "INJECTION"
            ]
            days += [dose.day for dose in lost.get(word.animal_id, ())]
            if any(word.said.overtaken(on) for on in days):
                treated.add((fam, word.animal_id))
    return [word for word in words if (family(word.key, {}), word.animal_id) not in treated]


__all__ = ["StandingWord", "standing_words"]
