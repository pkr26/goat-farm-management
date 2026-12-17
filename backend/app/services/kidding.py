"""Kidding."""

import secrets
from datetime import date, timedelta
from typing import TypedDict

from sqlalchemy import and_, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    HISTORY_OVERRIDE_REASON_PREFIX,
    MAX_ANIMAL_TAG_LENGTH,
    Animal,
    AnimalSource,
    AnimalStatus,
    BirthType,
    BreedingOutcome,
    BreedingRecord,
    Bucket,
    BucketMove,
    Farm,
    KiddingRecord,
    KidEntry,
    KidStatus,
    Task,
    TaskCategory,
    TaskStatus,
)
from ..models.species import GOAT_PROFILE
from ..utils import today, utcnow
from ._common import (
    _add_task,
    _clear_task_rejection,
    _kidding_record_of,
    _load_doe,
    _pending_tasks_for,
)
from .animals import (
    TAG_RESERVED_DETAIL,
    _tag_exists,
    awaits_batch_release,
    born_in_quarantine_clause,
    is_reserved_batch_tag,
    move_animal,
)

# Per-litter early-life parasite checks (health-03). Plain HEALTH_CHECK
# duties linked to the pregnancy, not to the dam: the dam's death or sale
# early-weans her kids and cancels her own duties, but an orphaned litter
# still needs both checks. skip_litter_checks_without_survivors closes them
# once no kid of the litter is left in the herd.
KID_COCCIDIOSIS_CHECK_KEY = "kid_coccidiosis_check"
KID_WEANING_PARASITE_CHECK_KEY = "kid_weaning_parasite_check"
KID_LITTER_CHECK_KEYS = (KID_COCCIDIOSIS_CHECK_KEY, KID_WEANING_PARASITE_CHECK_KEY)
# Coccidiosis peaks at 5-8 weeks of age (oocyst pressure builds in the
# kidding pen from about 3 weeks): the template catalogue's anti-coccidial
# drench is due at 1 month. The check precedes the peak.
KID_COCCIDIOSIS_CHECK_DAY = 28


# Where a kid lives with its dam until weaning: RECOVERY, or QUARANTINE for a
# litter born to a doe still in her purchase quarantine (breeding-01).
DEPENDENT_KID_BUCKETS = (Bucket.RECOVERY.value, Bucket.QUARANTINE.value)


def left_dams_care_clause(
    animal_id: ColumnElement[int] | InstrumentedAttribute[int] | int,
) -> ColumnElement[bool]:
    """A recorded move that took ``animal_id`` out of its dam's care.

    Out of RECOVERY (weaning, an orphan's early wean), or out of QUARANTINE to
    anywhere but RECOVERY: the batch release moves a dam's quarantine-born
    kids to RECOVERY with her (breeding-01), which is no weaning, while an
    orphan's release to the kid pens is. History overrides are corrections,
    never proof of weaning.
    """
    return and_(
        BucketMove.animal_id == animal_id,
        or_(
            BucketMove.from_bucket == Bucket.RECOVERY.value,
            and_(
                BucketMove.from_bucket == Bucket.QUARANTINE.value,
                BucketMove.to_bucket != Bucket.RECOVERY.value,
            ),
        ),
        func.coalesce(BucketMove.reason, "").not_like(f"{HISTORY_OVERRIDE_REASON_PREFIX}%"),
    )


def weaned_from_recovery_clause(
    animal: type[Animal] = Animal,
    *,
    on_or_before: date | None = None,
) -> ColumnElement[bool]:
    """``animal`` has a genuine recorded move out of RECOVERY, dated on or
    before ``on_or_before`` when given: the weaning's proof that it no longer
    depends on its dam.

    The one rule a weaning applies to the dam's other offspring, both when it
    decides whether she rests (services.tasks.complete_task) and when a
    tablet-dated weaning is dated (duties-02, services.tasks
    _dependants_left_after), so the two can never disagree. A farm-born adult
    keeps her dam_id and returns to RECOVERY for her own kidding; her earlier
    genuine exit shows she is no dependant of her dam. History overrides are
    corrections, never proof of weaning. Unlike left_dams_care_clause, a move
    out of QUARANTINE does not count: a weaning moves kids out of RECOVERY
    only, and reads no other pen.
    """
    move = aliased(BucketMove)
    genuine = select(move.id).where(
        move.animal_id == animal.id,
        move.from_bucket == Bucket.RECOVERY.value,
        func.coalesce(move.reason, "").not_like(f"{HISTORY_OVERRIDE_REASON_PREFIX}%"),
    )
    if on_or_before is not None:
        genuine = genuine.where(move.effective_date <= on_or_before)
    return genuine.correlate(animal).exists()


def _in_dams_care_clause() -> ColumnElement[bool]:
    """``Animal`` is a kid still in its dam's care, waiting for its weaning.

    In RECOVERY with no recorded move out of her care (left_dams_care_clause),
    or born in her purchase quarantine and never out of it since
    (born_in_quarantine_clause, breeding-01). A kid an owner put into the
    quarantine pen by a history override is neither: as before breeding-01,
    only RECOVERY holds the litter of a dam outside her batch quarantine.
    """
    left_care = select(BucketMove.id).where(left_dams_care_clause(Animal.id)).correlate(Animal)
    return or_(
        and_(Animal.current_bucket == Bucket.RECOVERY.value, ~left_care.exists()),
        born_in_quarantine_clause(),
    )


class InputShapeError(ValueError):
    """A request whose own dates or counts cannot describe a real kidding.

    Input-shape validation, not a raced lifecycle state: routers map it to
    422 while every other ValueError from ``record_kidding`` stays a 409.
    """


class LitterSizeError(InputShapeError):
    """A litter above the species' biological cap (goat ≤4).

    Input-shape validation, not a raced lifecycle state: routers map it to
    422 while every other ValueError from ``record_kidding`` stays a 409.
    """


class KidSpec(TypedDict):
    """One kid in a kidding record."""

    tag: str  # the router fills the auto "<doe>-K<n>" tag when left blank
    tag_is_explicit: bool
    sex: str
    birth_weight: float | None
    status: str
    mortality_reported_at: date | None
    colostrum_within_2h: bool | None  # None = not recorded
    navel_dipped: bool | None  # None = not recorded
    dam_rejected: bool


async def record_kidding(
    db: AsyncSession,
    farm: Farm,
    br: BreedingRecord,
    kidding_date: date,
    ease: str,
    notes: str,
    kids: list[KidSpec],
    placenta_passed: bool | None = None,
    mastitis_suspected: bool = False,
    created_by_id: int | None = None,
) -> KiddingRecord:
    """Record a kidding. Alive kids auto-create Animal rows (source=BORN,
    dam/sire linked, bucket=RECOVERY). Doe → RECOVERY; WEANING task at +60d,
    postpartum dam check + stall cleanout at +1d (GOAT_PROFILE
    .postpartum_care_lead_days), plus a kid-support duty for a litter that
    missed colostrum or was rejected by the dam. A live litter also gets its
    4-week coccidiosis check and its weaning-day parasite check (health-03).

    Only a confirmed, not-yet-delivered pregnancy of an ACTIVE doe can deliver:
    a sold/dead doe must not "deliver" new stock onto the farm. The kidding
    date must imply a plausible gestation (goats ~150 days) — the accepted
    window covers any real record while rejecting absurd dates that would
    silently corrupt gestation
    statistics. The caller must hold the breeding row's FOR UPDATE lock (and
    the doe's, in that order — animal → breeding → task), so the
    outcome/kidding guards above run against the latest committed state."""
    if br.outcome != BreedingOutcome.CONFIRMED_PREGNANT.value:
        raise ValueError("Kidding requires a confirmed pregnancy")
    if await _kidding_record_of(db, br) is not None:
        raise ValueError("This pregnancy already has a kidding record")
    doe = await _load_doe(db, br)
    if doe.status != AnimalStatus.ACTIVE.value:
        raise ValueError(f"{doe.tag_number} is {doe.status.lower()} — cannot record a kidding")
    profile = GOAT_PROFILE
    gestation = (kidding_date - br.breeding_date).days
    if br.service_date_estimated:
        # breeding-01: the service date is an estimate (the seller's "months
        # pregnant", an expected date, a scan's foetal age), often weeks off.
        # The kidding is anchored on what the farm did observe, the
        # confirmation: on or after it and within the longest goat gestation
        # of it. The 100-day floor would refuse a real kidding whenever the
        # estimate was too late.
        confirmed_on = br.ultrasound_result_date or br.breeding_date
        latest = confirmed_on + timedelta(days=profile.max_gestation_days)
        if not confirmed_on <= kidding_date <= latest:
            raise InputShapeError(
                f"A kidding for this pregnancy (confirmed {confirmed_on.isoformat()}, "
                "service date estimated) must be dated from its confirmation to "
                f"{profile.max_gestation_days} days after it ({latest.isoformat()})"
            )
    elif not profile.min_gestation_days <= gestation <= profile.max_gestation_days:
        # As deterministic an input-shape error as an over-cap litter: the request's own date is
        # absurd, no raced state is involved.
        raise InputShapeError(
            f"Delivery date implies a {gestation}-day gestation — goat "
            f"gestation is ~{profile.gestation_days} days (accepted window "
            f"{profile.min_gestation_days}–{profile.max_gestation_days} days)"
        )
    # breeding-01: a doe bought in kid can deliver during her 45-day
    # quarantine. She and her kids stay there (the kids are born into it) and
    # her purchase batch's release moves them on together. A doe in the
    # quarantine pen with no release pending (a home-bred doe, or one released
    # long ago, isolated there by an owner's override) has nothing to move
    # her kids out, so, as before breeding-01, she is moved out first.
    in_quarantine = doe.current_bucket == Bucket.QUARANTINE.value
    if in_quarantine and not await awaits_batch_release(db, doe):
        raise ValueError(
            f"{doe.tag_number} is in quarantine with no purchase-batch release pending — "
            "move her out of quarantine before recording the kidding"
        )
    # A doe cannot deliver before the scan that confirmed she was carrying.
    # The loss path enforces the same ordering (mark_aborted plus the
    # ck_breeding_loss_after_ultrasound CHECK); a late-entered result date
    # would otherwise leave a delivery predating its own confirmation.
    if br.ultrasound_result_date is not None and kidding_date < br.ultrasound_result_date:
        raise ValueError("Kidding date cannot predate the pregnancy confirmation")
    if len(kids) > profile.max_litter_size:
        raise LitterSizeError(
            f"A kidding cannot deliver more than "
            f"{profile.max_litter_size} kids (recorded {len(kids)})"
        )
    for kid in kids:
        mortality_date = kid["mortality_reported_at"]
        if kid["status"] == KidStatus.DIED.value:
            if mortality_date is None:
                raise ValueError("A died kid requires a mortality date")
            if mortality_date < kidding_date:
                raise ValueError("Kid mortality date cannot predate the kidding date")
            if mortality_date > today(farm.timezone):
                raise ValueError("Kid mortality date cannot be in the future")
        elif mortality_date is not None:
            raise ValueError("Only a died kid may have a mortality date")

    # The tag-namespace triggers (migration d3b5f7c9e024) key their advisory
    # locks on farm_id alone: an `animals` INSERT takes SHARE, while a tagged
    # STILLBORN `kid_entries` INSERT takes EXCLUSIVE. The kid loop below walks
    # the payload in order, so a litter listing a live kid before a stillborn
    # one asks for SHARE and then EXCLUSIVE on the same key inside a single
    # transaction. Two such kiddings in one farm each hold SHARE and each wait
    # for the other to drop it — a lock-upgrade deadlock that rolls the entire
    # kidding back and surfaces as a 500. Acquire the exclusive lock once, up
    # front: it is the very lock the stillborn insert would take anyway, so
    # this adds no new contention class, it only removes the upgrade.
    if any(kid["status"] == KidStatus.STILLBORN.value for kid in kids):
        await db.execute(select(func.pg_advisory_xact_lock(literal(farm.id))))

    # Parity is server-derived (clients never send it): her existing kidding
    # count + 1. Counted before `record` joins the session — sessions run
    # autoflush=False, so a pending row would be invisible to this SELECT and
    # double-counted on any later re-derivation; the pregnancy guard above
    # ensures this transaction has not flushed any KiddingRecord for her yet.
    prior_kiddings: int = (
        await db.execute(
            select(func.count())
            .select_from(KiddingRecord)
            .where(
                KiddingRecord.farm_id == farm.id,
                KiddingRecord.doe_id == doe.id,
            )
        )
    ).scalar_one()
    record = KiddingRecord(
        farm_id=farm.id,
        doe_id=doe.id,
        date=kidding_date,
        breeding_record_id=br.id,
        ease=ease,
        parity=prior_kiddings + 1,
        placenta_passed=placenta_passed,
        mastitis_suspected=mastitis_suspected,
        notes=notes or None,
        created_by_id=created_by_id,
    )
    db.add(record)
    await db.flush()

    alive_count = sum(1 for k in kids if k["status"] == KidStatus.ALIVE.value)
    # The litter cap above bounds delivered_count to the species maximum
    # (4 for goats), so the 1-4 map is total; the old >= 5 MULTIPLET branch
    # was unreachable dead code.
    birth_type: BirthType | None = {
        1: BirthType.SINGLE,
        2: BirthType.TWIN,
        3: BirthType.TRIPLET,
        4: BirthType.QUADRUPLET,
    }.get(len(kids))

    # Tags are unique per farm. Preserve the readable "<doe>-K<n>" when free,
    # then use a cryptographically unpredictable bounded fallback. A sequential
    # suffix loop lets an attacker pre-fill 50,000 tags and force 50,000 round
    # trips while the pregnancy/doe locks are held.
    assigned_tags: set[str] = set()

    def _fit_tag(base: str, suffix: str = "") -> str:
        """Fit a generated base and any collision suffix in VARCHAR(50)."""
        return f"{base[: MAX_ANIMAL_TAG_LENGTH - len(suffix)]}{suffix}"

    async def exists(candidate: str) -> bool:
        if await _tag_exists(db, farm.id, candidate):
            return True
        return (
            await db.execute(
                select(KidEntry.id).where(
                    KidEntry.farm_id == farm.id,
                    KidEntry.tag == candidate,
                )
            )
        ).scalar_one_or_none() is not None

    async def _unique_tag(base: str) -> str:
        readable = _fit_tag(base)
        if readable not in assigned_tags and not await exists(readable):
            assigned_tags.add(readable)
            return readable
        for _attempt in range(4):
            suffix = f"-A{secrets.token_hex(6)}"
            candidate = _fit_tag(base, suffix)
            if candidate in assigned_tags:
                continue
            if not await exists(candidate):
                assigned_tags.add(candidate)
                return candidate
        raise ValueError("Could not allocate a unique kid tag; retry the kidding request")

    for kid in kids:
        if kid["tag_is_explicit"]:
            tag = kid["tag"]
            if len(tag) > MAX_ANIMAL_TAG_LENGTH:
                raise ValueError(f"Kid tags cannot exceed {MAX_ANIMAL_TAG_LENGTH} characters")
            if is_reserved_batch_tag(tag):
                # The router refuses it first; the service holds the same
                # namespace reservation (ui-bug-05) for any other caller.
                raise InputShapeError(TAG_RESERVED_DETAIL)
            if tag in assigned_tags or await exists(tag):
                raise ValueError("A kid tag already exists in this farm")
            assigned_tags.add(tag)
        else:
            tag = await _unique_tag(kid["tag"])

        entry = KidEntry(
            farm_id=farm.id,
            kidding_record_id=record.id,
            tag=tag or None,
            sex=kid["sex"],
            birth_weight=kid["birth_weight"],
            status=kid["status"],
            mortality_reported_at=kid["mortality_reported_at"],
            colostrum_within_2h=kid["colostrum_within_2h"],
            navel_dipped=kid["navel_dipped"],
            dam_rejected=kid["dam_rejected"],
        )
        db.add(entry)
        await db.flush()
        # DIED is a neonatal mortality after a live birth, not a stillbirth:
        # retain an Animal record in DEAD state for lineage and mortality
        # traceability, while keeping it out of the active herd.
        if kid["status"] != KidStatus.STILLBORN.value:
            # Kids stay with the doe in RECOVERY until weaning (in quarantine
            # while she is there, breeding-01).
            born_bucket = Bucket.QUARANTINE.value if in_quarantine else Bucket.RECOVERY.value
            animal = Animal(
                farm_id=farm.id,
                tag_number=tag,
                sex=kid["sex"],
                breed=doe.breed,
                source=AnimalSource.BORN.value,
                date_of_birth=kidding_date,
                birth_type=birth_type.value if birth_type else None,
                dam_id=doe.id,
                sire_id=br.buck_id,
                birth_weight=kid["birth_weight"],
                current_bucket=born_bucket,
                status=(
                    AnimalStatus.ACTIVE.value
                    if kid["status"] == KidStatus.ALIVE.value
                    else AnimalStatus.DEAD.value
                ),
                status_date=(
                    kid["mortality_reported_at"] if kid["status"] == KidStatus.DIED.value else None
                ),
                status_notes=(
                    "Neonatal mortality recorded" if kid["status"] == KidStatus.DIED.value else None
                ),
                mortality_reported_at=kid["mortality_reported_at"],
            )
            db.add(animal)
            await db.flush()
            db.add(
                BucketMove(
                    animal_id=animal.id,
                    from_bucket=None,
                    to_bucket=born_bucket,
                    effective_date=kidding_date,
                    reason="Born",
                    created_by_id=created_by_id,
                )
            )
            entry.animal_id = animal.id

    # Doe goes to RECOVERY (fresh pen) whether she was in DELIVERY or still
    # in PREGNANCY_LATE. A doe still in quarantine stays there with her kids
    # until her batch's release (breeding-01).
    if not in_quarantine:
        move_animal(
            db,
            doe,
            Bucket.RECOVERY.value,
            "Kidded",
            created_by_id=created_by_id,
            context="kidding",
            reference_date=kidding_date,
            # Delivery is an authoritative lifecycle fact. A hold remains
            # active, but it must not leave the doe classified as pregnant
            # after delivery.
            allow_restricted_reclassification=True,
        )

    # Locked + re-checked like the leftover skip below: a concurrent user-skip
    # of the KIDDING_DUE duty (the skip endpoint allows form-linked duties)
    # must survive — never flip a committed SKIPPED back to DONE.
    for task in await _pending_tasks_for(
        db,
        farm.id,
        for_update=True,
        breeding_record_id=br.id,
        category=TaskCategory.KIDDING_DUE.value,
    ):
        if task.status == TaskStatus.PENDING.value:
            task.status = TaskStatus.DONE.value
            task.completed_by_id = created_by_id
            task.completed_at = utcnow()
            _clear_task_rejection(task)
    # Flush before the leftover query: sessions run autoflush=False, so this
    # keeps the DB row in step with the DONE stamped above (the re-check under
    # the lock below is the actual guard against clobbering it back to SKIPPED).
    await db.flush()
    # Leftover pre-kidding tasks (ET+TT vaccine, move to DELIVERY) are moot
    # once she has kidded — skip them so they don't linger as overdue noise.
    # Locked + re-checked like skip_pending_tasks_for_animal: a concurrently
    # committed completion must survive.
    for task in await _pending_tasks_for(db, farm.id, for_update=True, breeding_record_id=br.id):
        if task.status == TaskStatus.PENDING.value:
            task.status = TaskStatus.SKIPPED.value
            task.skipped_by_id = None
            task.skipped_at = utcnow()
            task.skip_reason = "Kidding recorded; remaining pregnancy duty no longer applies"
            _clear_task_rejection(task)

    if alive_count:
        await _add_task(
            db,
            farm.id,
            f"Wean kids of {doe.tag_number}; doe → RESTING",
            kidding_date + timedelta(days=profile.weaning_days),
            TaskCategory.WEANING,
            animal_id=doe.id,
            breeding_record_id=br.id,
            title_key="wean_kids",
            title_args={
                "tag": doe.tag_number,
                "due_date": (kidding_date + timedelta(days=profile.weaning_days)).isoformat(),
            },
        )
    else:
        mortality_dates = [
            kid["mortality_reported_at"]
            for kid in kids
            if kid["status"] == KidStatus.DIED.value and kid["mortality_reported_at"] is not None
        ]
        recovery_anchor = max([kidding_date, *mortality_dates])
        await _add_task(
            db,
            farm.id,
            f"Move {doe.tag_number} to RESTING after postpartum recovery",
            recovery_anchor + timedelta(days=profile.postpartum_recovery_days),
            TaskCategory.BUCKET_MOVE,
            animal_id=doe.id,
            breeding_record_id=br.id,
            title_key="move_to_resting",
            title_args={
                "tag": doe.tag_number,
                "due_date": (
                    recovery_anchor + timedelta(days=profile.postpartum_recovery_days)
                ).isoformat(),
            },
        )
    # Husbandry standards: the fresh doe gets a next-day dam check (HEALTH_CHECK
    # auto-routes to the farm's VET preset role) and the kidding stall a
    # cleanout; a litter that missed colostrum or was rejected by the dam needs
    # hands-on support on the same schedule. Added only after the leftover-skip
    # sweep above — that sweep closes every still-pending duty linked to this
    # breeding, so these must join the session after it, never before.
    postpartum_due = kidding_date + timedelta(days=profile.postpartum_care_lead_days)
    await _add_task(
        db,
        farm.id,
        f"Post-kidding dam check: {doe.tag_number} — placenta passed? "
        "udder/mastitis check, warm water, light feed, clean hindquarters",
        postpartum_due,
        TaskCategory.HEALTH_CHECK,
        animal_id=doe.id,
        breeding_record_id=br.id,
        title_key="post_kidding_dam_check",
        title_args={"tag": doe.tag_number, "due_date": postpartum_due.isoformat()},
    )
    await _add_task(
        db,
        farm.id,
        f"Clean & disinfect kidding stall: {doe.tag_number} — "
        "remove soiled bedding, disinfect, re-bed dry",
        postpartum_due,
        TaskCategory.CLEANING,
        animal_id=doe.id,
        breeding_record_id=br.id,
        title_key="kidding_stall_cleanout",
        title_args={"tag": doe.tag_number, "due_date": postpartum_due.isoformat()},
    )
    if any(
        kid["status"] == KidStatus.ALIVE.value
        and (kid["dam_rejected"] or kid["colostrum_within_2h"] is False)
        for kid in kids
    ):
        await _add_task(
            db,
            farm.id,
            f"Kid support: bottle-feed / colostrum replacer for {doe.tag_number}'s litter",
            postpartum_due,
            TaskCategory.HEALTH_CHECK,
            animal_id=doe.id,
            breeding_record_id=br.id,
            title_key="kid_support",
            title_args={"tag": doe.tag_number, "due_date": postpartum_due.isoformat()},
        )
    if alive_count:
        # Early-life parasite checks for the litter (health-03). Diagnosis
        # first: the coccidiostat and the drench follow the vet plan and the
        # sample results, never a calendar dose.
        coccidiosis_due = kidding_date + timedelta(days=KID_COCCIDIOSIS_CHECK_DAY)
        await _add_task(
            db,
            farm.id,
            f"Kid coccidiosis check: {doe.tag_number}'s litter at 4 weeks — look for scours, "
            "take a pen dung sample for oocysts; coccidiostat only as the vet plan says",
            coccidiosis_due,
            TaskCategory.HEALTH_CHECK,
            breeding_record_id=br.id,
            title_key=KID_COCCIDIOSIS_CHECK_KEY,
            title_args={"tag": doe.tag_number, "due_date": coccidiosis_due.isoformat()},
        )
        weaning_due = kidding_date + timedelta(days=profile.weaning_days)
        await _add_task(
            db,
            farm.id,
            f"Weaning parasite check: {doe.tag_number}'s kids — FAMACHA eyelid score and a "
            "pooled dung egg count; deworm only the kids the results or the vet call for",
            weaning_due,
            TaskCategory.HEALTH_CHECK,
            breeding_record_id=br.id,
            title_key=KID_WEANING_PARASITE_CHECK_KEY,
            title_args={"tag": doe.tag_number, "due_date": weaning_due.isoformat()},
        )
    await db.flush()
    return record


async def skip_litter_checks_without_survivors(db: AsyncSession, farm: Farm, animal: Animal) -> int:
    """Skip a litter's pending early-life checks once its last kid leaves.

    Called when ``animal`` leaves the herd (death, sale or cull; the caller
    holds its row lock). A farm-born animal keeps its birth KidEntry for
    life, so this is a cheap no-op for adults: only a litter that still has
    a pending check is examined. The litter's kidding record is locked (the
    same sibling mutex replan_dam_after_last_kid_death takes) before asking
    whether any other kid of the litter is still ACTIVE, so two simultaneous
    final departures cannot each see the other kid and leave the checks.
    """
    breeding_record_id = (
        await db.execute(
            select(KiddingRecord.breeding_record_id)
            .join(KidEntry, KidEntry.kidding_record_id == KiddingRecord.id)
            .where(
                KidEntry.farm_id == farm.id,
                KidEntry.animal_id == animal.id,
                KiddingRecord.farm_id == farm.id,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if breeding_record_id is None:
        return 0

    litter_checks = (
        Task.farm_id == farm.id,
        Task.breeding_record_id == breeding_record_id,
        Task.status == TaskStatus.PENDING.value,
        Task.title_key.in_(KID_LITTER_CHECK_KEYS),
        Task.animal_id.is_(None),
    )
    if (await db.execute(select(Task.id).where(*litter_checks).limit(1))).first() is None:
        return 0
    kidding_id = (
        await db.execute(
            select(KiddingRecord.id)
            .where(
                KiddingRecord.farm_id == farm.id,
                KiddingRecord.breeding_record_id == breeding_record_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if kidding_id is None:
        return 0
    survivor = (
        await db.execute(
            select(Animal.id)
            .join(KidEntry, KidEntry.animal_id == Animal.id)
            .where(
                KidEntry.farm_id == farm.id,
                KidEntry.kidding_record_id == kidding_id,
                Animal.farm_id == farm.id,
                Animal.id != animal.id,
                Animal.status == AnimalStatus.ACTIVE.value,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if survivor is not None:
        return 0
    skipped = 0
    # Locked + re-checked like the kidding leftover skip: a concurrently
    # committed completion must survive.
    for check in (
        (await db.execute(select(Task).where(*litter_checks).order_by(Task.id).with_for_update()))
        .scalars()
        .all()
    ):
        if check.status != TaskStatus.PENDING.value:
            continue
        check.status = TaskStatus.SKIPPED.value
        check.skipped_by_id = None
        check.skipped_at = utcnow()
        check.skip_reason = "No kid of this litter is left in the herd"
        _clear_task_rejection(check)
        skipped += 1
    await db.flush()
    return skipped


async def replan_dam_after_last_kid_death(
    db: AsyncSession,
    farm: Farm,
    child: Animal,
    death_date: date,
) -> bool:
    """Replace a stale weaning plan when a kidding's final survivor dies.

    The animal status row and its KidEntry are two views of the same neonatal
    outcome. Keep them aligned, then schedule the same no-survivor recovery
    path used when a kidding starts with no live kids. Returns true only when
    the dam was actually replanned.
    """
    profile = GOAT_PROFILE
    # KidStatus.DIED records a *neonatal* mortality after a live birth, yet
    # every death routes through here (change_status calls it for any DEAD
    # transition) and KidEntry.animal_id is set once at birth and never
    # cleared. Realign the birth entry only while the child is still a
    # dependent young — one that has lived in its birth cohort since
    # delivery. A weaned juvenile or adult born on this farm keeps its ALIVE
    # birth outcome: that row is an immutable delivery fact, and flipping it
    # on a later death silently corrupts twin-rate / kids-per-kidding stats.
    # The bucket alone is not enough — a farm-born doe who later kids returns
    # to RECOVERY as a dam while her own birth entry still exists — so also
    # require that the child never left its birth cohort. A from_bucket row
    # by itself is not proof of that: history_override moves bypass
    # LEGAL_BUCKET_TRANSITIONS entirely (bucket_transition_error returns None
    # for that context), so an owner correcting a data-entry mistake can
    # round-trip the birth bucket without the kid ever weaning. So the test
    # is "left the birth cohort for any reason that is not a history
    # override". Kids are born into RECOVERY (with the dam) and only the
    # weaning duty (or a manual move) ever takes them out. A dam that kids in
    # her purchase quarantine (breeding-01) keeps her kids there until her
    # batch's release moves them to RECOVERY with her, which is no weaning;
    # a kid an owner later put in the quarantine pen is no such kid.
    if child.current_bucket not in DEPENDENT_KID_BUCKETS:
        return False
    in_dams_care = (
        await db.execute(
            select(Animal.id).where(Animal.id == child.id, _in_dams_care_clause()).limit(1)
        )
    ).scalar_one_or_none()
    if in_dams_care is None:
        return False
    entry = (
        await db.execute(
            select(KidEntry)
            .where(KidEntry.farm_id == farm.id, KidEntry.animal_id == child.id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if entry is None:
        return False
    kidding = (
        await db.execute(
            select(KiddingRecord)
            .where(
                KiddingRecord.id == entry.kidding_record_id,
                KiddingRecord.farm_id == farm.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if kidding is None:
        return False

    entry.status = KidStatus.DIED.value
    entry.mortality_reported_at = death_date

    # Every sibling-death transaction takes the shared kidding mutex, then
    # the dam, before asking whether a survivor remains. Two simultaneous
    # final deaths therefore cannot each observe the other kid as ACTIVE and
    # both leave the obsolete weaning plan behind.
    dam = (
        await db.execute(
            select(Animal)
            .where(Animal.id == kidding.doe_id, Animal.farm_id == farm.id)
            # A dam-retirement request already owns this row and later locks
            # her RECOVERY kids. This child-death request owns one such kid,
            # so waiting here would invert the lock order and deadlock. Fail
            # fast; the API maps PostgreSQL's lock-not-available to a retryable
            # 409 and rolls this death transaction back intact.
            .with_for_update(nowait=True)
        )
    ).scalar_one_or_none()

    surviving_id = (
        await db.execute(
            select(Animal.id)
            .join(KidEntry, KidEntry.animal_id == Animal.id)
            .where(
                KidEntry.farm_id == farm.id,
                KidEntry.kidding_record_id == kidding.id,
                Animal.farm_id == farm.id,
                Animal.id != child.id,
                Animal.status == AnimalStatus.ACTIVE.value,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if surviving_id is not None:
        return False

    now = utcnow()

    if dam is None or dam.status != AnimalStatus.ACTIVE.value:
        return False
    # Her litter's plan runs from RECOVERY, or from her purchase quarantine
    # while its release is pending (breeding-01): the release takes her to
    # RECOVERY, where the postpartum duty below moves her on. A dam the owner
    # isolated in the quarantine pen by override keeps the plan she has, as
    # before breeding-01: her weaning duty still completes from there.
    if dam.current_bucket != Bucket.RECOVERY.value and not await awaits_batch_release(db, dam):
        return False

    for task in await _pending_tasks_for(
        db,
        farm.id,
        for_update=True,
        animal_id=dam.id,
        category=TaskCategory.WEANING.value,
    ):
        # A doe can have retained historical duties from more than one
        # kidding. Close only this litter's duty: cancelling every duty for the
        # dam can erase a newer live litter's day-60 plan. New rows carry the
        # breeding link; the due-date fallback repairs pre-link legacy rows.
        if task.breeding_record_id not in (None, kidding.breeding_record_id):
            continue
        if task.breeding_record_id is None and task.due_date != kidding.date + timedelta(
            days=profile.weaning_days
        ):
            continue
        task.status = TaskStatus.SKIPPED.value
        task.skipped_by_id = None
        task.skipped_at = now
        task.skip_reason = "Final surviving kid died; weaning no longer applies"
        _clear_task_rejection(task)

    # Historical correction can put a doe through a second kidding while an
    # older litter still has a retained RECOVERY kid. If that older litter then
    # loses its final survivor, the newer dependent litter must keep the dam in
    # RECOVERY and retain its own weaning plan. A genuine prior RECOVERY exit
    # proves that an adult child merely returned to this bucket later and is no
    # longer dependent; history overrides deliberately do not prove weaning.
    other_dependent_id = (
        await db.execute(
            select(Animal.id)
            .where(
                Animal.farm_id == farm.id,
                Animal.dam_id == dam.id,
                Animal.id != child.id,
                Animal.status == AnimalStatus.ACTIVE.value,
                _in_dams_care_clause(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if other_dependent_id is not None:
        await db.flush()
        return False

    recorded_mortalities = [
        value
        for value in (
            (
                await db.execute(
                    select(KidEntry.mortality_reported_at).where(
                        KidEntry.farm_id == farm.id,
                        KidEntry.kidding_record_id == kidding.id,
                        KidEntry.mortality_reported_at.is_not(None),
                    )
                )
            ).scalars()
        )
        if value is not None
    ]
    recovery_anchor: date = max([kidding.date, death_date, *recorded_mortalities])
    due: date = recovery_anchor + timedelta(days=profile.postpartum_recovery_days)
    existing = (
        await db.execute(
            select(Task)
            .where(
                Task.farm_id == farm.id,
                Task.animal_id == dam.id,
                Task.breeding_record_id == kidding.breeding_record_id,
                Task.category == TaskCategory.BUCKET_MOVE.value,
                Task.status == TaskStatus.PENDING.value,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if existing is None:
        await _add_task(
            db,
            farm.id,
            f"Move {dam.tag_number} to RESTING after postpartum recovery",
            due,
            TaskCategory.BUCKET_MOVE,
            animal_id=dam.id,
            breeding_record_id=kidding.breeding_record_id,
            title_key="move_to_resting",
            title_args={"tag": dam.tag_number, "due_date": due.isoformat()},
        )
    else:
        existing.due_date = due
    await db.flush()
    return True
