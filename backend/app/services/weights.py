"""Dosing-weight plausibility for a goat in quarantine (quarantine-v2 round
B, repair 1: design D11, IR11; R7: the day-4 drench is dosed by each goat's
weighed weight).

Every weight writer applies the one cap (models/species
credible_weight_problem: 150 kg). A goat ACTIVE in QUARANTINE has her day-4
drench (levamisole and the salicylanilides have a narrow safety margin)
dosed from her quarantine weight, so a slipped decimal point (140 for 14 kg)
must not pass: a weight 3 times or a third of her reference asks for a
re-weigh confirmation (``weight_confirmed``). Her reference: her latest
earlier weight since her purchase, else her batch's average weight, else the
Osmanabadi weight-for-age for her typed age (her own recorded age otherwise;
a purchase stub's batch-average age never counts, R28). With no reference
only the cap applies. Herd goats keep the cap alone (a months-old reference
legitimately differs 3x in a growing kid).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Animal, AnimalStatus, Bucket, PurchaseBatch, WeightRecord
from ..models.species import WEIGHT_PLAUSIBILITY_FACTOR, breed_weight_for_age
from .quarantine_steps import quarantine_dob

REFERENCE_EARLIER_WEIGHT = "EARLIER_WEIGHT"
REFERENCE_BATCH_AVERAGE = "BATCH_AVERAGE"
REFERENCE_BREED_AGE = "BREED_AGE"
_DAYS_PER_MONTH = 30.4375


@dataclass(frozen=True)
class WeightQuestion:
    """A weight to confirm: ``reference`` kg of ``reference_kind``."""

    tag: str
    weight_kg: float
    reference_kg: float
    reference_kind: str


async def dosing_weight_problem(
    db: AsyncSession,
    animal: Animal,
    weight_kg: float,
    on: date,
    *,
    typed_age_months: Decimal | float | None = None,
) -> WeightQuestion | None:
    """The re-weigh question for her weight (see the module docstring), or
    None."""
    if (
        animal.status != AnimalStatus.ACTIVE.value
        or animal.current_bucket != Bucket.QUARANTINE.value
        or animal.purchase_batch_id is None
    ):
        return None
    reference: float | None = None
    kind = ""
    since = animal.purchase_date or date.min
    earlier = (
        await db.execute(
            select(WeightRecord.weight_kg)
            .where(
                WeightRecord.farm_id == animal.farm_id,
                WeightRecord.animal_id == animal.id,
                WeightRecord.date >= since,
                WeightRecord.date <= on,
            )
            .order_by(WeightRecord.date.desc(), WeightRecord.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if earlier is not None and float(earlier) > 0:
        reference, kind = float(earlier), REFERENCE_EARLIER_WEIGHT
    if reference is None:
        batch = await db.get(PurchaseBatch, animal.purchase_batch_id)
        average = batch.avg_weight_kg if batch is not None else None
        if average is not None and float(average) > 0:
            reference, kind = float(average), REFERENCE_BATCH_AVERAGE
    if reference is None:
        age: float | None = float(typed_age_months) if typed_age_months is not None else None
        if age is None:
            dob = quarantine_dob(animal)
            if dob is not None:
                age = (on - dob).days / _DAYS_PER_MONTH
        if age is not None:
            reference, kind = breed_weight_for_age(age, animal.sex), REFERENCE_BREED_AGE
    if reference is None or reference <= 0:
        return None
    factor = WEIGHT_PLAUSIBILITY_FACTOR
    if weight_kg >= reference * factor or weight_kg <= reference / factor:
        return WeightQuestion(animal.tag_number, weight_kg, round(reference, 2), kind)
    return None


__all__ = [
    "REFERENCE_BATCH_AVERAGE",
    "REFERENCE_BREED_AGE",
    "REFERENCE_EARLIER_WEIGHT",
    "WeightQuestion",
    "dosing_weight_problem",
]
