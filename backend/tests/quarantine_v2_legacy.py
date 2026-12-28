"""quarantine-v2 re-baselines: the facts a test written before the protocol
v2 needs before its batch vaccine is recorded.

The protocol v2 holds a goat in batch quarantine off PPR, goat pox, FMD, HS
and CCPP while her quarantine drench is owed, within 7 days after a drench,
and in the week before a drench step that lists her (the one deferral rule's
QUARANTINE_DRENCH_SPACING, R11). Tests written for v1 recorded a batch's
vaccine with no drench before it; on v2 the crew drenches on day 4 first.
``seed_quarantine_drench`` writes that day-4 drench straight to the log, one
batch-linked DEWORMING record per goat of the batch in quarantine, as the
day-4 step's record would, and leaves the step itself as it was.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, Bucket, HealthEvent, PurchaseBatch, VaccineTemplate


async def seed_quarantine_drench(
    batch_id: int,
    *,
    on: date | None = None,
    product_name: str = "Fenbendazole",
) -> list[int]:
    """The batch's quarantine drench for its goats in quarantine, dated ``on``
    (default: its protocol day 4). Returns the new records' ids."""
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None, batch_id
        day = on or (batch.protocol_anchor_date or batch.date) + timedelta(days=3)
        template = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == "Deworming"))
        ).scalar_one()
        goats = list(
            (
                await db.execute(
                    select(Animal)
                    .where(
                        Animal.purchase_batch_id == batch_id,
                        Animal.current_bucket == Bucket.QUARANTINE.value,
                    )
                    .order_by(Animal.id)
                )
            ).scalars()
        )
        events = [
            HealthEvent(
                farm_id=batch.farm_id,
                animal_id=goat.id,
                purchase_batch_id=batch_id,
                date=day,
                type="DEWORMING",
                product_name=product_name,
                disease_target="Deworming",
                schedule_template_name=template.name,
                schedule_template_id=template.id,
            )
            for goat in goats
        ]
        db.add_all(events)
        await db.commit()
        return [int(event.id) for event in events]
