"""The one source of what a quarantine drench withholds from a goat
(quarantine-v2 round B, repair 5; design 4, IR31).

A quarantine drench gives four drug groups. A medicine caution may tell the crew
to leave one out for a goat: levamisole late in pregnancy, closantel within 21
days of another, a drug whose withdrawal would take a male out of Bakrid's lot.
A group so left out counts as given by that drench, in every reader (the
planner, the lists, the worm counts, the vaccine spacing): she is not asked the
four drugs again for it.

``withheld_groups`` asks services/medicines itself: for each group a drench did
not give, it runs the caution computation for that goat and day as if the
missing drug had been given. There is no second list of rules here. The answer
is stored with the record when it is saved (``health_events.withheld_classes``),
and a mark that stands on today's facts counts too: so a scan that later dates
her earlier never takes back a correct drench, and a pregnancy entered late
still explains one.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from types import MappingProxyType

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Animal, HealthEvent, HealthEventType
from ..models import medicine_reference as ref
from ..models.medicine_reference import (
    ANTHELMINTIC_CLASSES,
    FLUKICIDE_ONLY_SUBSTANCES,
    classes_of,
)

# The cautions whose remedy is to leave the drug out for that goat.
LEAVE_IT_OUT: frozenset[str] = frozenset(
    {
        "LEVAMISOLE_LATE_PREGNANCY",
        "LEVAMISOLE_WITH_ORGANOPHOSPHATE",
        "IMIDOCARB_SAME_DAY",
        "SALICYLANILIDE_REPEAT",
        "CLOSANTEL_YEARLY_LIMIT",
        "BAKRID_WITHDRAWAL",
    }
)
# The quarantine drench's drug of each group (Q18).
GROUP_DRUG: Mapping[str, str] = MappingProxyType(
    {
        next(iter(classes_of({drug}))): drug
        for drug in ("ivermectin", "fenbendazole", "levamisole", "closantel")
    }
)
# The group a caution names; a Bakrid mark is the drug's that was judged.
_NAMED_GROUP: Mapping[str, str] = MappingProxyType(
    {
        kind: next(iter(classes_of({drug})))
        for kind, drug in (
            ("LEVAMISOLE_LATE_PREGNANCY", "levamisole"),
            ("LEVAMISOLE_WITH_ORGANOPHOSPHATE", "levamisole"),
            ("IMIDOCARB_SAME_DAY", "levamisole"),
            ("SALICYLANILIDE_REPEAT", "closantel"),
            ("CLOSANTEL_YEARLY_LIMIT", "closantel"),
        )
    }
)


def given_groups(substances: frozenset[str]) -> frozenset[str]:
    """The quarantine drench's groups these substances give (a flukicide alone
    gives none)."""
    kept = {code for code in substances if code not in FLUKICIDE_ONLY_SUBSTANCES}
    return frozenset(classes_of(kept)) & frozenset(ANTHELMINTIC_CLASSES)


async def withheld_groups(
    db: AsyncSession, farm_id: int, drenches: Mapping[tuple[int, date], frozenset[str]]
) -> dict[tuple[int, date], frozenset[str]]:
    """{(goat, dose day): the groups a caution tells the crew to leave out}, of
    the groups her drench of that day (its substances) did not give."""
    from .medicines import RowFacts, _bakrid_cautions, _substance_cautions

    if not drenches:
        return {}
    goats = {
        goat.id: goat
        for goat in (
            await db.execute(
                select(Animal).where(
                    Animal.farm_id == farm_id, Animal.id.in_({goat for goat, _day in drenches})
                )
            )
        ).scalars()
    }
    judged: dict[tuple[date, str], dict[int | None, RowFacts]] = defaultdict(dict)
    for (goat_id, day), substances in drenches.items():
        for group, drug in GROUP_DRUG.items():
            if group in given_groups(substances) or goat_id not in goats:
                continue
            hold = ref.unregistered_withdrawal([drug], "ORAL")
            until = day + timedelta(days=hold.days)
            together = tuple(sorted({*substances, drug}))
            judged[(day, group)][goat_id] = RowFacts(
                animal_id=goat_id,
                substances=together,
                given_product_ids=(),
                withdrawal=hold,
                course_days=1,
                first_dose=day,
                last_dose=day,
                rule_until=until,
                until=until,
                manure_heap_until=None,
                anti_coccidial_unknown=False,
                sources=(together,),
            )
    found: dict[tuple[int, date], set[str]] = defaultdict(set)
    for (day, group), rows in judged.items():
        mine = [goats[goat_id] for goat_id in rows if goat_id is not None]
        cautions = [
            *await _substance_cautions(db, farm_id, goats, rows, on_the_day=True),
            *await _bakrid_cautions(
                db,
                farm_id,
                mine,
                rows,
                event_type=HealthEventType.DEWORMING.value,
                route="ORAL",
            ),
        ]
        for caution in cautions:
            if caution.animal_id is None or caution.kind not in LEAVE_IT_OUT:
                continue
            if _NAMED_GROUP.get(caution.kind, group) == group:
                found[(caution.animal_id, day)].add(group)
    return {key: frozenset(groups) for key, groups in found.items()}


async def store_withheld(db: AsyncSession, farm_id: int, events: Sequence[HealthEvent]) -> None:
    """Keep with each new drench record the groups its goat's cautions left
    out, as they stood when it was saved."""
    drenches = {
        (event.animal_id, event.dosed_on or event.date): frozenset(event.substances or ())
        for event in events
        if event.animal_id is not None and event.type == HealthEventType.DEWORMING.value
    }
    partial = {
        key: substances
        for key, substances in drenches.items()
        if given_groups(substances) and given_groups(substances) < frozenset(ANTHELMINTIC_CLASSES)
    }
    if not partial:
        return
    withheld = await withheld_groups(db, farm_id, partial)
    for event in events:
        key = (event.animal_id or 0, event.dosed_on or event.date)
        if key in partial:
            event.withheld_classes = sorted(withheld.get(key, frozenset()))
    await db.flush()


__all__ = ["GROUP_DRUG", "LEAVE_IT_OUT", "given_groups", "store_withheld", "withheld_groups"]
