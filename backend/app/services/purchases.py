"""Purchases & quarantine."""

# MAX_BATCH_COUNT / MAX_AGE_MONTHS live in models.py.

from collections.abc import Sequence
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import CompoundSelect, func, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    MAX_AGE_MONTHS,
    MAX_ANIMAL_TAG_LENGTH,
    MAX_BATCH_COUNT,
    Animal,
    AnimalSource,
    AnimalStatus,
    Bucket,
    BucketMove,
    Farm,
    KidEntry,
    PurchaseBatch,
    PurchasePurpose,
    Transaction,
    TransactionCategory,
    TransactionType,
    WeightRecord,
    quarantine_schedule,
)
from ..models.species import credible_weight_problem
from ..utils import add_months, allocate_money, money
from ._common import _add_protocol_task
from .animals import BATCH_TAG_SHAPE, TAG_RESERVED_DETAIL, is_reserved_batch_tag
from .quarantine_steps import quarantine_programme_enabled

# The HS programme's seeded name (Q7: the quarantine gives HS where enabled).
HS_PROGRAMME = "Haemorrhagic Septicaemia (HS)"


class EarTagError(ValueError):
    """A batch's ear tags cannot be used as given (a wrong count, a blank, a
    reserved B12-01 shape, or a tag entered twice or already on the farm).

    Input validation, not a raced state: the router answers 422 with the
    message, which names the offending tag."""


def _purchase_batch_tag(batch_id: int, number: int, width: int) -> str:
    """The short generated tag of one batch goat: ``B{batch id}-{number}``,
    the number zero-padded to ``width`` digits (B12-01, B12-02 …)."""
    tag = f"B{batch_id}-{number:0{width}d}"
    if len(tag) > MAX_ANIMAL_TAG_LENGTH:
        raise ValueError(f"Generated purchase tag exceeds {MAX_ANIMAL_TAG_LENGTH} characters")
    return tag


def normalise_batch_ear_tags(ear_tags: Sequence[str], count: int) -> list[str]:
    """The batch's ear tags, trimmed like POST /api/animals trims a tag, one
    per goat in entry order (the i-th tag is the i-th goat, and so takes the
    i-th individual arrival weight).

    Refuses a list of the wrong length, a blank, a tag in the reserved
    B12-01 shape (manual entry never takes it, so no one can pre-claim a
    batch's generated numbers) and a tag entered twice, letter case aside
    (two goats 'OSM-7' and 'osm-7' are one mistyped ear tag)."""
    if len(ear_tags) != count:
        raise EarTagError(f"Enter exactly {count} ear tags, one per goat — {len(ear_tags)} given")
    tags = [tag.strip() for tag in ear_tags]
    seen: set[str] = set()
    for position, tag in enumerate(tags, start=1):
        if not tag:
            raise EarTagError(f"Ear tag {position} is blank — enter one tag per goat")
        if len(tag) > MAX_ANIMAL_TAG_LENGTH:
            raise EarTagError(f"Ear tag '{tag}' is longer than {MAX_ANIMAL_TAG_LENGTH} characters")
        if is_reserved_batch_tag(tag):
            raise EarTagError(TAG_RESERVED_DETAIL)
        folded = tag.lower()
        if folded in seen:
            raise EarTagError(f"Ear tag '{tag}' is entered twice")
        seen.add(folded)
    return tags


async def _ear_tag_already_on_farm(
    db: AsyncSession, farm_id: int, tags: Sequence[str]
) -> str | None:
    """The first of ``tags`` the farm's tag namespace already holds, letter
    case aside: an animal's tag, or a kid entry's (a stillborn kid keeps its
    tag with no animal row, and the database trigger
    ``uq_stillborn_tag_farm_namespace`` holds animals to it)."""
    folded = [tag.lower() for tag in tags]
    held: CompoundSelect[tuple[str]] = union_all(
        select(func.lower(Animal.tag_number)).where(
            Animal.farm_id == farm_id, func.lower(Animal.tag_number).in_(folded)
        ),
        select(func.lower(KidEntry.tag)).where(
            KidEntry.farm_id == farm_id,
            KidEntry.tag.is_not(None),
            func.lower(KidEntry.tag).in_(folded),
        ),
    )
    taken = {str(tag) for tag in (await db.execute(held)).scalars()}
    return next((tag for tag in tags if tag.lower() in taken), None)


async def _taken_batch_tag_numbers(db: AsyncSession, farm_id: int, batch_id: int) -> set[int]:
    """Numbers of ``B{batch_id}-<n>`` the farm's tag namespace already holds.

    Only a row written before the reservation can hold one: the batch id was
    flushed in this transaction, no other batch can share it, and manual
    entry (POST /api/animals, a kid's tag, a batch's ear tags) refuses the
    shape. The read runs in the batch's own transaction, before its animals
    are inserted; ``uq_animal_tag_per_farm`` stays the backstop (the router's
    retryable 409)."""
    prefix = f"b{batch_id}-%"
    held: CompoundSelect[tuple[str]] = union_all(
        select(Animal.tag_number.label("tag")).where(
            Animal.farm_id == farm_id, func.lower(Animal.tag_number).like(prefix)
        ),
        select(KidEntry.tag.label("tag")).where(
            KidEntry.farm_id == farm_id, func.lower(KidEntry.tag).like(prefix)
        ),
    )
    numbers: set[int] = set()
    for tag in (await db.execute(held)).scalars():
        match = BATCH_TAG_SHAPE.fullmatch(str(tag).strip())
        if match is not None and int(match.group(1)) == batch_id:
            numbers.add(int(match.group(2)))
    return numbers


async def _generated_batch_tags(
    db: AsyncSession, farm_id: int, batch_id: int, count: int
) -> list[str]:
    """``count`` short sequential tags for a batch: B12-01, B12-02 …, the
    number zero-padded to at least two digits and to the digits of the
    largest number used (the digits of ``count`` unless a legacy row holds
    one of the numbers), so a batch's tags sort in number order. A number a
    legacy row already holds, in any case or padding, is skipped."""
    taken = await _taken_batch_tag_numbers(db, farm_id, batch_id)
    numbers: list[int] = []
    candidate = 0
    while len(numbers) < count:
        candidate += 1
        if candidate not in taken:
            numbers.append(candidate)
    width = max(2, len(str(numbers[-1])))
    return [_purchase_batch_tag(batch_id, number, width) for number in numbers]


def _estimated_dob_from_age(batch_date: date, avg_age_months: float) -> date:
    """Approximate a decimal-month age without discarding its fraction.

    Whole months use calendar arithmetic (and therefore retain the existing
    month-end clamping rule).  The remaining fraction interpolates between the
    two adjacent whole-month anchors on that *same* calendar scale, with
    ordinary half-up rounding to a whole day — e.g. ``7.5`` means seven
    calendar months plus about half of the preceding calendar month.

    The fraction deliberately does NOT use a fixed mean month length: a mean
    30.44-day fraction measured against a calendar-month base overshoots short
    months, so "0.99 of a month" subtracted across a February landed EARLIER
    than the next whole-month anchor — an animal declared younger was dated
    older, shifting age-based vaccine due dates and recipe-day boundaries in
    the wrong direction.  Interpolating over the anchors' actual day span
    keeps estimated_dob monotonically earlier-or-equal as stated age grows.
    """
    age = Decimal(str(avg_age_months))
    whole_months = int(age)
    newer_anchor = add_months(batch_date, -whole_months)
    older_anchor = add_months(batch_date, -(whole_months + 1))
    fractional_days = int(
        ((age - whole_months) * (newer_anchor - older_anchor).days).to_integral_value(
            rounding=ROUND_HALF_UP
        )
    )
    return newer_anchor - timedelta(days=fractional_days)


async def schedule_quarantine_tasks(db: AsyncSession, farm: Farm, batch: PurchaseBatch) -> None:
    """Create one auditable protocol series for a batch that has animals: the
    scheduled steps of protocol v2 it gets (models.quarantine_schedule: the
    HS steps where its protocol gives HS, the day-30 vet visit for a batch of
    females or breeding sires, the arrival duty's long-hot-journey rider)."""
    for item in quarantine_schedule(batch):
        await _add_protocol_task(db, batch, item)


async def create_purchase_batch(
    db: AsyncSession,
    farm: Farm,
    batch_date: date,
    supplier: str,
    count: int,
    avg_age_months: float | None,
    avg_weight_kg: float | None,
    total_price: float | None,
    notes: str,
    create_animals: bool,
    created_by_id: int | None = None,
    sex: str = "F",
    origin_market: str | None = None,
    transport_hours: int | None = None,
    seller_health_history: str | None = None,
    individual_weights_kg: list[float] | None = None,
    ear_tags: Sequence[str] | None = None,
    purpose: str = PurchasePurpose.FATTENING.value,
) -> PurchaseBatch:
    """Create a purchase batch, optionally stub N animals into QUARANTINE,
    auto-generate the 45-day quarantine task schedule, and book the expense.
    Stub sex is explicit (a bought buck must not become a breeding-candidate
    "doe"); an explicit ₹0 price books a ₹0 expense, and an omitted price
    books a flagged ₹0 expense (never invisible inventory).

    The stubs take ``ear_tags`` (one per goat, in order) when given, and are
    otherwise numbered B{batch id}-01, B{batch id}-02 … (ui-bug-05).

    ``purpose`` (decision-7-extras): a BREEDING_SIRE batch (males only)
    creates its stubs kept for breeding (``retain_as_sire``)."""
    if count < 1:
        raise ValueError("Batch count must be at least 1")
    if count > MAX_BATCH_COUNT:
        raise ValueError(f"Batch count is capped at {MAX_BATCH_COUNT} per batch")
    if sex not in ("M", "F"):
        raise ValueError("Batch sex must be M or F")
    if purpose not in {member.value for member in PurchasePurpose}:
        raise ValueError("Batch purpose must be FATTENING or BREEDING_SIRE")
    if purpose == PurchasePurpose.BREEDING_SIRE.value and sex != "M":
        # Mirrors ck_purchase_batches_purpose (the schema refuses it first).
        raise ValueError("Only a batch of males can be bought as breeding bucks.")
    keep_for_breeding = purpose == PurchasePurpose.BREEDING_SIRE.value
    if total_price is not None and total_price < 0:
        raise ValueError("Total price cannot be negative")
    if avg_age_months is not None and not 0 <= avg_age_months <= MAX_AGE_MONTHS:
        raise ValueError(f"Average age must be between 0 and {MAX_AGE_MONTHS} months")
    if avg_weight_kg is not None and avg_weight_kg < 0:
        raise ValueError("Average weight cannot be negative")
    if transport_hours is not None and not 0 <= transport_hours <= 240:
        # Mirrors ck_purchase_batches_transport_hours.
        raise ValueError("Transport hours must be between 0 and 240")
    if individual_weights_kg is not None and len(individual_weights_kg) != count:
        raise ValueError("Individual arrival weights must supply exactly one value per animal")
    if individual_weights_kg is not None and any(weight <= 0 for weight in individual_weights_kg):
        # WeightRecord rows must satisfy ck_weight_records_weight_positive.
        raise ValueError("Individual arrival weights must be positive")
    given_ear_tags: list[str] | None = None
    if ear_tags is not None:
        if not create_animals:
            raise ValueError("Ear tags need the batch's animals to be created")
        given_ear_tags = normalise_batch_ear_tags(ear_tags, count)
        clash = await _ear_tag_already_on_farm(db, farm.id, given_ear_tags)
        if clash is not None:
            raise EarTagError(f"Ear tag '{clash}' already exists on this farm")
    exact_total_price = money(total_price) if total_price is not None else None
    batch = PurchaseBatch(
        farm_id=farm.id,
        date=batch_date,
        supplier=supplier or None,
        origin_market=origin_market or None,
        transport_hours=transport_hours,
        seller_health_history=seller_health_history or None,
        count=count,
        sex=sex,
        avg_age_months=avg_age_months,
        avg_weight_kg=avg_weight_kg,
        total_price=exact_total_price,
        purpose=purpose,
        notes=notes or None,
        created_by_id=created_by_id,
        # quarantine-v2 (Q7, R23): the protocol gives HS on days 18 and 39
        # only where the farm's HS programme is on, fixed at purchase.
        hs_in_protocol=quarantine_programme_enabled(farm, HS_PROGRAMME),
    )
    db.add(batch)
    await db.flush()

    if create_animals:
        # ui-bug-05: the goats' real ear tags when given, else short numbers a
        # worker can read aloud and paint on a goat (B12-01). These tags are
        # the goat's identity in pickers, duty titles and the health log; the
        # former B12-<12 hex>-0001 made workers match '…dc391be343a9-0004' to
        # a goat in the shed. Batch ids are predictable, so the numbers are no
        # secret: the B<n>-<n> shape is reserved from manual entry instead
        # (services.animals.is_reserved_batch_tag), and generation skips any
        # number a legacy row holds. Generated after the batch id is flushed,
        # in the batch's own transaction.
        tags = (
            given_ear_tags
            if given_ear_tags is not None
            else await _generated_batch_tags(db, farm.id, batch.id, count)
        )
        # Allocate integer paise rather than rounding N independent divisions:
        # for a tiny total (₹0.02 / 4), ordinary rounding makes three ₹0.01
        # shares and a negative remainder. Every share here is non-negative
        # and the exact sum remains the booked expense.
        per_head_prices: list[Decimal | None] = []
        if exact_total_price is not None:
            per_head_prices.extend(allocate_money(exact_total_price, count))
        else:
            per_head_prices.extend([None] * count)
        animals = [
            Animal(
                farm_id=farm.id,
                tag_number=tag,
                sex=sex,
                source=AnimalSource.PURCHASED.value,
                current_bucket=Bucket.QUARANTINE.value,
                status=AnimalStatus.ACTIVE.value,
                purchase_date=batch_date,
                purchase_price=per_head_price,
                seller_name=supplier or None,
                purchase_batch_id=batch.id,
                retain_as_sire=keep_for_breeding,
                estimated_dob=(
                    # `is not None`: a 0-month (newborn) average age means the
                    # batch date itself, not "unknown age" — age-based vaccine
                    # scheduling breaks on a missing DOB.
                    _estimated_dob_from_age(batch_date, avg_age_months)
                    if avg_age_months is not None
                    else None
                ),
            )
            for tag, per_head_price in zip(tags, per_head_prices, strict=True)
        ]
        # One ORM flush lets PostgreSQL/SQLAlchemy's insertmanyvalues path
        # persist and RETURN all generated animal ids as a set.  Flushing in
        # this loop used to turn a valid 1,000-head purchase into 1,000
        # sequential network round trips before any moves could be written.
        db.add_all(animals)
        await db.flush()
        db.add_all(
            [
                BucketMove(
                    animal_id=animal.id,
                    from_bucket=None,
                    to_bucket=Bucket.QUARANTINE.value,
                    effective_date=batch_date,
                    reason=f"Purchase batch #{batch.id}",
                    created_by_id=created_by_id,
                )
                for animal in animals
            ]
        )
        # quarantine-v2 round B, repair 1 (IR11): every weight writer applies
        # the one species cap (the route refuses it first, with its words).
        for weight in (*(individual_weights_kg or ()), avg_weight_kg or 0.0):
            problem = credible_weight_problem(weight)
            if problem is not None:
                raise ValueError(problem)
        if individual_weights_kg is not None:
            # Positional pairing: the i-th weight belongs to the i-th animal,
            # i.e. the i-th ear tag given, or the generated tag's i-th number
            # — the only order a client submitting per-head weights can rely
            # on.
            db.add_all(
                [
                    WeightRecord(
                        animal_id=animal.id,
                        date=batch_date,
                        weight_kg=weight,
                        notes="Arrival weight (individual)",
                        created_by_id=created_by_id,
                    )
                    for animal, weight in zip(animals, individual_weights_kg, strict=True)
                ]
            )
        elif avg_weight_kg is not None and avg_weight_kg > 0:
            db.add_all(
                [
                    WeightRecord(
                        animal_id=animal.id,
                        date=batch_date,
                        weight_kg=avg_weight_kg,
                        notes="Estimated from purchase batch average",
                        created_by_id=created_by_id,
                    )
                    for animal in animals
                ]
            )
        await schedule_quarantine_tasks(db, farm, batch)

    # Every batch books an expense row — an unpriced batch still acquires
    # countable inventory, so it books ₹0 and says so in plain text instead
    # of acquiring animals cost-free and invisibly on the books.
    purchase_note = f"Purchase batch #{batch.id}: {count} animals"
    if supplier:
        purchase_note += f" from {supplier}"
    if exact_total_price is None:
        purchase_note += " — no price recorded (₹0 booked)"
    db.add(
        Transaction(
            farm_id=farm.id,
            date=batch_date,
            type=TransactionType.EXPENSE.value,
            category=TransactionCategory.ANIMAL_PURCHASE.value,
            amount=exact_total_price if exact_total_price is not None else money(0),
            notes=purchase_note,
            created_by_id=created_by_id,
            source_type="PURCHASE_BATCH",
            source_id=batch.id,
        )
    )
    await db.flush()
    return batch
