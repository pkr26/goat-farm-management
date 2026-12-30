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

quarantine-v2 round B, repair 4: the crew takes the day-1 pooled dung sample
before that drench (R4). A batch drenched 14 or more days ago with no pooled
sample is owed the safety fluke drench (R16 (2), IR20), which these tests are
not about and which would hold the batch's vaccines as any drench due does. So
the seeded drench comes with its baseline (``seed_pooled_baseline``): the pool
of day 1, read with no worm or liver fluke eggs. The day-1 step stays as it was.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import (
    Animal,
    AnimalTestResult,
    AnimalTestSample,
    Bucket,
    Farm,
    HealthEvent,
    PurchaseBatch,
    VaccineTemplate,
)


async def seed_pooled_baseline(batch_id: int) -> None:
    """The batch's day-1 pooled dung sample (up to 10 of its goats in
    quarantine), recorded by the farm's owner and read with no worm eggs and,
    on its sedimentation, no liver fluke or amphistome eggs. Once per batch;
    nothing for an emptied one."""
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None, batch_id
        goats = [
            int(goat)
            for goat in (
                await db.execute(
                    select(Animal.id)
                    .where(
                        Animal.purchase_batch_id == batch_id,
                        Animal.current_bucket == Bucket.QUARANTINE.value,
                    )
                    .order_by(Animal.id)
                    .limit(10)
                )
            ).scalars()
        ]
        known = (
            await db.execute(
                select(AnimalTestSample.id)
                .where(
                    AnimalTestSample.purchase_batch_id == batch_id,
                    AnimalTestSample.kind == "FEC_POOLED",
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if known is not None or not goats:
            return
        owner_id = (await db.get_one(Farm, batch.farm_id)).owner_id
        pool = AnimalTestSample(
            farm_id=batch.farm_id,
            purchase_batch_id=batch_id,
            kind="FEC_POOLED",
            sampled_on=batch.date,
            pool_animal_ids=goats,
            tests_requested=["FEC"],
            recorded_by_id=owner_id,
        )
        db.add(pool)
        await db.flush()
        db.add(
            AnimalTestResult(
                farm_id=batch.farm_id,
                sample_id=pool.id,
                test="FEC",
                result="NEGATIVE",
                resulted_on=batch.date,
                fec_method="MCMASTER",
                multiplication_factor=50,
                eggs_counted=0,
                strongyle_epg=0,
                sedimentation_done=True,
                fasciola_epg=0,
                amphistome_epg=0,
                recorded_by_id=owner_id,
            )
        )
        await db.commit()


async def seed_quarantine_drench(
    batch_id: int,
    *,
    on: date | None = None,
    product_name: str = "Fenbendazole",
) -> list[int]:
    """The batch's quarantine drench for its goats in quarantine, dated ``on``
    (default: its protocol day 4), after its day-1 pooled dung sample
    (``seed_pooled_baseline``). Returns the new records' ids."""
    await seed_pooled_baseline(batch_id)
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
