"""Farm-local and animal-lifecycle chronology policies."""

from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Animal,
    BreedingRecord,
    BucketMove,
    Farm,
    HealthEvent,
    KiddingRecord,
    WeightRecord,
    live_health_event,
)
from ..models.helpers import herd_recorded_service_clause
from ..utils import today


def require_farm_not_future(value: date, farm: Farm, field_name: str) -> None:
    """Reject a calendar event after this farm's current business date."""
    if value > today(farm.timezone):
        raise ValueError(f"{field_name} cannot be in the future for this farm")


def require_animal_event_chronology(
    animal: Animal, value: date, event_name: str, *, allow_before_purchase: bool = False
) -> None:
    """An operational event cannot predate birth or farm acquisition.

    ``allow_before_purchase`` (hfu-16) admits a record of what happened
    before the farm bought the animal: a dose the seller gave, from the
    seller's card. It still cannot predate the birth date.
    """
    if animal.effective_dob is not None and value < animal.effective_dob:
        raise ValueError(f"{event_name} cannot predate {animal.tag_number}'s recorded birth date")
    if (
        not allow_before_purchase
        and animal.purchase_date is not None
        and value < animal.purchase_date
    ):
        raise ValueError(
            f"{event_name} cannot predate {animal.tag_number}'s recorded purchase date"
        )


async def require_status_after_recorded_facts(
    db: AsyncSession, animal: Animal, status_date: date
) -> None:
    """Reject a terminal status dated before a later factual animal event.

    The caller holds the animal row lock. Weight, health, breeding, loss and
    kidding writers take that same lock before adding facts, so the maxima
    cannot race between this check and the status commit. Planned dates (task
    due dates, expected kidding, withdrawal end) are intentionally excluded.

    A sire's actual service date is a fact about him; later ultrasound/loss or
    kidding belongs to the doe's physiology and may legitimately occur after
    a sire was sold or died, so those later cycle boundaries constrain only
    the doe.
    """
    breeding_facts = (
        select(
            func.max(BreedingRecord.breeding_date).label("latest_breeding_date"),
            func.max(BreedingRecord.ultrasound_result_date)
            .filter(BreedingRecord.doe_id == animal.id)
            .label("latest_ultrasound_result_date"),
            func.max(BreedingRecord.loss_date)
            .filter(BreedingRecord.doe_id == animal.id)
            .label("latest_loss_date"),
        )
        .where(
            BreedingRecord.farm_id == animal.farm_id,
            or_(BreedingRecord.doe_id == animal.id, BreedingRecord.buck_id == animal.id),
        )
        .subquery()
    )
    latest_weight = (
        select(func.max(WeightRecord.date))
        .where(
            WeightRecord.farm_id == animal.farm_id,
            WeightRecord.animal_id == animal.id,
        )
        .scalar_subquery()
    )
    latest_health = (
        select(func.max(HealthEvent.date))
        .where(
            HealthEvent.farm_id == animal.farm_id,
            HealthEvent.animal_id == animal.id,
            # hfu-09: a voided record is no fact about the animal.
            live_health_event(),
        )
        .scalar_subquery()
    )
    latest_kidding = (
        select(func.max(KiddingRecord.date))
        .where(
            KiddingRecord.farm_id == animal.farm_id,
            KiddingRecord.doe_id == animal.id,
        )
        .scalar_subquery()
    )
    latest_move = (
        select(func.max(BucketMove.effective_date))
        # The initial placement records when the row entered this farm's
        # ledger; for historical imports it is not proof the animal was alive
        # on that entry date. Later bucket transitions are real lifecycle
        # facts and therefore do constrain a terminal status date.
        .where(
            BucketMove.farm_id == animal.farm_id,
            BucketMove.animal_id == animal.id,
            BucketMove.from_bucket.is_not(None),
        )
        .scalar_subquery()
    )
    row = (
        await db.execute(
            select(
                latest_weight.label("latest_weight_date"),
                latest_health.label("latest_health_date"),
                breeding_facts.c.latest_breeding_date,
                breeding_facts.c.latest_ultrasound_result_date,
                breeding_facts.c.latest_loss_date,
                latest_kidding.label("latest_kidding_date"),
                latest_move.label("latest_bucket_move_date"),
            )
        )
    ).one()
    facts = [value for value in row if value is not None]
    latest_fact = max(facts) if facts else None
    if latest_fact is not None and status_date < latest_fact:
        raise ValueError(
            f"Status change cannot predate {animal.tag_number}'s latest recorded "
            f"lifecycle event on {latest_fact.isoformat()}"
        )


async def require_purchase_before_recorded_facts(
    db: AsyncSession,
    animal: Animal,
    purchase_date: date,
    *,
    field_name: str = "Purchase date",
    seller_records_bind: bool = True,
) -> None:
    """Reject an acquisition date moved after an already-recorded animal fact.

    Writers of these facts lock the animal first. Finance correction holds the
    same row lock, so the earliest-fact boundary cannot change between this
    check and synchronising the animal and its initial bucket placement.

    A seller's record (quarantine-v2, R9 (5): health_events.given_before_purchase,
    the stored flag, never 'dated before the purchase date') is not something
    that happened on this farm. ``seller_records_bind=False`` (a purchase-date
    correction) leaves those out, so recording the seller's dose does not
    freeze the purchase date; an estimated birth date still cannot follow
    them. A correction never moves the purchase date before a seller's dose
    either: a dose given before the purchase stays on or before it.
    """
    breeding_facts = (
        select(
            # breeding-01: an estimated service date (a doe bought in kid, a
            # pregnancy found when a herd is onboarded) is no fact observed
            # on this farm, so it never freezes the purchase date. Its
            # confirmation is, and still binds through the result date.
            func.min(BreedingRecord.breeding_date)
            .filter(herd_recorded_service_clause())
            .label("first_breeding_date"),
            func.min(BreedingRecord.ultrasound_result_date)
            .filter(BreedingRecord.doe_id == animal.id)
            .label("first_ultrasound_result_date"),
            func.min(BreedingRecord.loss_date)
            .filter(BreedingRecord.doe_id == animal.id)
            .label("first_loss_date"),
        )
        .where(
            BreedingRecord.farm_id == animal.farm_id,
            or_(BreedingRecord.doe_id == animal.id, BreedingRecord.buck_id == animal.id),
        )
        .subquery()
    )
    first_weight = (
        select(func.min(WeightRecord.date))
        .where(
            WeightRecord.farm_id == animal.farm_id,
            WeightRecord.animal_id == animal.id,
        )
        .scalar_subquery()
    )
    seller_records_excluded = (
        [HealthEvent.given_before_purchase.is_(False)] if not seller_records_bind else []
    )
    if not seller_records_bind:
        latest_seller_dose = (
            await db.execute(
                select(func.max(HealthEvent.date)).where(
                    HealthEvent.farm_id == animal.farm_id,
                    HealthEvent.animal_id == animal.id,
                    HealthEvent.given_before_purchase.is_(True),
                    live_health_event(),
                )
            )
        ).scalar_one_or_none()
        if latest_seller_dose is not None and purchase_date < latest_seller_dose:
            raise ValueError(
                f"{field_name} cannot precede {animal.tag_number}'s dose given before purchase "
                f"on {latest_seller_dose.isoformat()}: a seller's dose stays on or before the "
                "purchase date"
            )
    first_health = (
        select(func.min(HealthEvent.date))
        .where(
            HealthEvent.farm_id == animal.farm_id,
            HealthEvent.animal_id == animal.id,
            *seller_records_excluded,
            live_health_event(),
        )
        .scalar_subquery()
    )
    first_kidding = (
        select(func.min(KiddingRecord.date))
        .where(
            KiddingRecord.farm_id == animal.farm_id,
            KiddingRecord.doe_id == animal.id,
        )
        .scalar_subquery()
    )
    first_subsequent_move = (
        select(func.min(BucketMove.effective_date))
        .where(
            BucketMove.farm_id == animal.farm_id,
            BucketMove.animal_id == animal.id,
            BucketMove.from_bucket.is_not(None),
        )
        .scalar_subquery()
    )
    row = (
        await db.execute(
            select(
                first_weight.label("first_weight_date"),
                first_health.label("first_health_date"),
                breeding_facts.c.first_breeding_date,
                breeding_facts.c.first_ultrasound_result_date,
                breeding_facts.c.first_loss_date,
                first_kidding.label("first_kidding_date"),
                first_subsequent_move.label("first_subsequent_move_date"),
            )
        )
    ).one()
    facts = [value for value in row if value is not None]
    earliest_fact = min(facts) if facts else None
    if earliest_fact is not None and purchase_date > earliest_fact:
        raise ValueError(
            f"{field_name} cannot follow {animal.tag_number}'s earliest recorded "
            f"lifecycle event on {earliest_fact.isoformat()}"
        )
