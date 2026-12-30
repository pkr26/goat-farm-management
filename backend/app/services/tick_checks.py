"""Tick checks of a pen's acaricide treatment (medicine-fu-01).

Principles audit pa-27 part 2 and owner decision OD-7 (research P11): before a
pen (or a quarantine batch) is treated for ticks, the crew counts the live
adult ticks on 5 goats by ear tag; 5 to 7 days later a recheck duty counts
them again. A verdict of FAILED (models/medicine_reference.tick_verdict: a
fall under 9 in 10 from at least 20 ticks, confirmed, the pen treated by the
label) moves the farm's tick drug from the pyrethroids to amitraz, then to the
drug the vet names (DAHD: rotational use of different acaricides), for every
class the treatment gave, and re-treats the pen now.

* tick_check_ask: whether a record asks the tick question, and which goats
  may be counted (never a late-pregnant or kidding doe, never one given an
  acaricide in the 7 days before). The medicine check and the write call it
  with the same rows;
* validate_tick_check and create_tick_check: the write's answer, its marked
  goats and its recheck duty;
* record_tick_recheck: the recount, its verdict, the duty's close and a
  failure's follow-ups (a re-treat duty, and a buy-amitraz duty for the owner
  when the farm has none on its list); the goats of the quarantine pen, or of a
  batch, are re-treated where they are (_retreat_places): those still in the
  quarantine shed by the shed's own duty (services/shed_retreat, the settle
  step), never by a second one beside it;
* void_tick_recheck: the owner's (or the same-day rechecker's) correction of
  a wrong recheck, kept in tick_check_audit; the treatment record and its
  hold are never touched;
* void_entry_tick_checks: the record void's hand-off (services/health_void);
* farm_tick_failures: the one reader of the farm's tick state.

Every statement reading health_events applies live_health_event (hfu-09): a
voided record is no acaricide dose and no marked goat's row. Lock order (the
recheck and its correction): the farm's manual-duty queue, the check, then
the duties in ascending id.

A quarantine batch's tick duties name the batch in title_args only, never
with Task.purchase_batch_id: that link marks a step of the batch's quarantine
protocol (services._common._add_protocol_task), whose steps gate its day-45
release. Any tick condition on the release is the quarantine protocol's own
rule (quarantine-v2).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import String, and_, func, or_, select
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from ..models import (
    MAX_TASK_TITLE_LENGTH,
    Animal,
    AnimalStatus,
    Bucket,
    Farm,
    HealthEvent,
    MedicineProduct,
    MedicineProductSubstance,
    PurchaseBatch,
    Task,
    TaskCategory,
    TaskStatus,
    TickCheck,
    TickCheckAudit,
    TickCheckGoat,
    User,
    live_health_event,
)
from ..models import medicine_reference as ref
from ..models.helpers import QUARANTINE_LEAVE_OUT_CLAUSE, TICK_NEXT_DRUG_TEXT
from ..schemas.common import (
    TICK_CHECK_GOATS_REASON,
    TICK_CHECK_REQUIRED_REASON,
    TICK_FAILURE_CONFIRM_REASON,
    TICK_RECHECK_WINDOW_REASON,
    ReasonedHTTPException,
    lifecycle_conflict,
)
from ..utils import business_date, today, utcnow
from ._common import _add_task
from .breeding import arrival_late_pregnant_looks, open_pregnancy_days
from .tasks import complete_task, lock_manual_task_queue, skip_task

if TYPE_CHECKING:
    from ..schemas.tick_checks import TickCheckIn, TickRecheckIn
    from .medicines import RowFacts

# ---------------------------------------------------------------------------
# Refusals (byte-pinned: lib/server-error-phrases.ts maps the reasons first)
# ---------------------------------------------------------------------------
TICK_CHECK_REQUIRED_DETAIL = (
    "This treatment gives an acaricide to a pen: answer the tick question (tick_check)"
)
TICK_CHECK_GOATS_DETAIL = "The counted goats are not the ones this record may count ({problem})"
TICK_RECHECK_WINDOW_DETAIL = (
    "The tick recheck is counted between {start} and {end}, never after today"
)
TICK_FAILURE_CONFIRM_DETAIL = (
    "These counts would record that the drug failed: confirm the counts and say whether "
    "the pen was treated by the label (failure_confirmed, application_ok)"
)
TICK_CHECK_NOT_FOUND_DETAIL = "Tick check not found"
TICK_CHECK_VOIDED_DETAIL = "This tick check was voided with its treatment record"
TICK_RECHECK_DONE_DETAIL = "This tick check is already rechecked"
TICK_RECHECK_NONE_DETAIL = "This tick check has no recheck"
TICK_RECHECK_DUTY_CLOSED_DETAIL = "This tick check's recheck duty is no longer pending"
TICK_RECHECK_NOT_ASSIGNED_DETAIL = "This duty is not assigned to you"
TICK_RECHECK_VOID_COUNTED_ONLY_DETAIL = "Only a counted check's recheck can be voided"
TICK_RECHECK_VOID_NOTHING_DETAIL = "This tick check has no recheck result to void"
TICK_RECHECK_VOID_DENIED_DETAIL = (
    "Only the farm owner, or whoever saved the recheck on the same farm day, can void it"
)
# The reasons a duty closes when its check no longer stands.
TICK_CHECK_VOIDED_REASON = "Its treatment record was voided"
TICK_RECHECK_VOIDED_REASON = "The tick recheck that asked for this was voided"

TICK_RECHECK_KEY = "tick_recheck"
TICK_RETREAT_KEY = "tick_retreat"
BUY_TICK_DRUG_KEY = "buy_tick_drug"
TICK_FOLLOW_UP_KEYS: tuple[str, ...] = (TICK_RETREAT_KEY, BUY_TICK_DRUG_KEY)
# The title_key of a duty that closes only through its tick-check page.
FORM_LINKED_TITLE_KEYS: frozenset[str] = frozenset({TICK_RECHECK_KEY})
# Tags a recheck duty's args carry (its marked goats).
TICK_TITLE_TAGS = ref.TICK_CHECK_GOATS


@dataclass(frozen=True)
class TickFailure:
    """A class the farm recorded as failed: the drug (the first of its class
    the check's treatment gave) and the day of its latest live FAILED
    recheck."""

    cls: str
    substance: str
    on: date
    check_id: int


async def farm_tick_failures(db: AsyncSession, farm_id: int) -> dict[str, TickFailure]:
    """The farm's tick state (one statement): each acaricide class's latest
    live FAILED recheck, where a check fails every class its treatment gave.
    A voided check, or a voided recheck result, never counts."""
    rows = (
        await db.execute(
            select(TickCheck.id, TickCheck.substances, TickCheck.classes, TickCheck.counted_on)
            .where(
                TickCheck.farm_id == farm_id,
                TickCheck.voided_at.is_(None),
                TickCheck.result == "FAILED",
            )
            .order_by(TickCheck.counted_on, TickCheck.id)
        )
    ).all()
    failures: dict[str, TickFailure] = {}
    for check_id, substances, classes, counted_on in rows:
        given = ref.ordered(substances or ())
        for cls in classes or ():
            of_class = [code for code in given if cls in ref.SUBSTANCE_BY_CODE[code].classes]
            failures[str(cls)] = TickFailure(
                str(cls), of_class[0] if of_class else given[0], counted_on, int(check_id)
            )
    return {cls: failures[cls] for cls in ref.ACARICIDE_CLASSES if cls in failures}


def tick_drug_of(failures: Mapping[str, TickFailure]) -> ref.TickDrug:
    return ref.farm_tick_drug(failures)


async def farm_tick_drug_for(db: AsyncSession, farm_id: int) -> ref.TickDrug:
    """The farm's tick drug (PYRETHROID, AMITRAZ or VET)."""
    return tick_drug_of(await farm_tick_failures(db, farm_id))


# ---------------------------------------------------------------------------
# Titles
# ---------------------------------------------------------------------------
def fit_tags(
    prefix: str, tags: Sequence[str], suffix: str, *, limit: int = MAX_TASK_TITLE_LENGTH
) -> str:
    """``prefix`` + the whole tags that fit, joined with ', ' (then ' +N' for
    the rest) + ``suffix``, at most ``limit`` characters: never a cut tag."""
    for shown in range(len(tags), -1, -1):
        rest = len(tags) - shown
        listed = ", ".join(tags[:shown])
        tail = f" +{rest}" if rest else ""
        title = f"{prefix}{listed}{tail}{suffix}"
        if len(title) <= limit:
            return title
    return f"{prefix}+{len(tags)}{suffix}"[:limit]


def _pen_label(bucket: str | None, batch_id: int | None) -> str:
    """A duty title's pen: the bucket code, or the purchase batch by its id
    (the '[Batch #id]' every batch duty names)."""
    if bucket is not None:
        return bucket
    return f"batch #{batch_id}" if batch_id is not None else "batch"


# ---------------------------------------------------------------------------
# The question (the medicine check and the write)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class TickAsk:
    """The tick question of a pen's or batch's acaricide treatment.

    ``asked`` false: LATE (more than TICK_RECHECK_TO_DAYS after the treatment:
    a recheck is no longer possible), SAME_TREATMENT (a COUNTED or NOT_COUNTED
    check of this pen or batch sharing a class stands for this treatment:
    ``existing_check_id``) or SPOT_ONLY_PEN (a late-pregnant or kidding pen is
    spot-treated only)."""

    asked: bool
    reason: str
    existing_check_id: int | None
    treated_on: date
    recheck_from: date
    recheck_to: date
    substances: tuple[str, ...]
    classes: tuple[str, ...]
    count_goats: int
    eligible_animal_ids: tuple[int, ...]
    ineligible: tuple[tuple[int, str], ...]
    # The record's rows giving an acaricide: animal id -> its row's codes.
    acaricide_animal_ids: tuple[int, ...]


def _dose_days(first: date, last: date) -> Iterable[date]:
    return ref.course_dose_days(first, last)


async def _recent_acaricide_animals(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], *, start: date, end: date
) -> set[int]:
    """The animals given a live acaricide dose on a day in [start, end] (one
    statement over the animals' recent acaricide records)."""
    if not animal_ids:
        return set()
    first_day = func.coalesce(HealthEvent.dosed_on, HealthEvent.date)
    rows = (
        await db.execute(
            select(
                HealthEvent.animal_id,
                HealthEvent.date,
                HealthEvent.dosed_on,
                HealthEvent.course_days,
            ).where(
                HealthEvent.farm_id == farm_id,
                HealthEvent.animal_id.in_(sorted(set(animal_ids))),
                first_day >= start - timedelta(days=ref.MAX_COURSE_DAYS),
                first_day <= end,
                HealthEvent.substances.has_any(array(list(ref.ACARICIDES), type_=String)),
                live_health_event(),
            )
        )
    ).all()
    found: set[int] = set()
    for animal_id, day, dosed_on, course in rows:
        if animal_id is None:
            continue
        first = dosed_on or day
        last = ref.last_dose_day(day, dosed_on, course)
        if any(start <= dose_day <= end for dose_day in _dose_days(first, last)):
            found.add(int(animal_id))
    return found


async def tick_check_ask(
    db: AsyncSession,
    farm_id: int,
    *,
    event_type: str,
    scope: str,
    bucket: str | None,
    purchase_batch_id: int | None,
    rows: Mapping[int | None, RowFacts],
    animals: Sequence[Animal],
    exempt: bool,
    business_day: date,
) -> TickAsk | None:
    """The tick question (R14) of a TREATMENT record of a pen or batch that
    is neither a seller's dose nor a banned drug already given (``exempt``)
    and whose written rows give an acaricide; None otherwise. Constant in the
    pen's size: the same-treatment probe, the open pregnancies of the female
    rows (recorded, or seen late at arrival) and the rows' recent acaricide
    doses (four statements at most)."""
    if event_type != "TREATMENT" or scope not in ("bucket", "batch") or exempt:
        return None
    giving = [
        row
        for row in rows.values()
        if row.animal_id is not None and set(row.substances) & set(ref.ACARICIDES)
    ]
    if not giving:
        return None
    substances = ref.ordered(
        code for row in giving for code in row.substances if code in ref.ACARICIDES
    )
    classes = ref.acaricide_classes_of(substances)
    treated_on = max(row.last_dose for row in giving)
    recheck_from = treated_on + timedelta(days=ref.TICK_RECHECK_FROM_DAYS)
    recheck_to = treated_on + timedelta(days=ref.TICK_RECHECK_TO_DAYS)
    acaricide_ids = tuple(sorted(int(row.animal_id) for row in giving if row.animal_id is not None))

    def answer(asked: bool, reason: str, **extra: Any) -> TickAsk:
        return TickAsk(
            asked=asked,
            reason=reason,
            existing_check_id=extra.get("existing"),
            treated_on=treated_on,
            recheck_from=recheck_from,
            recheck_to=recheck_to,
            substances=substances,
            classes=classes,
            count_goats=extra.get("count", 0),
            eligible_animal_ids=extra.get("eligible", ()),
            ineligible=extra.get("ineligible", ()),
            acaricide_animal_ids=acaricide_ids,
        )

    if scope == "bucket" and bucket in ref.SPOT_TREAT_ONLY_BUCKETS:
        return answer(False, "SPOT_ONLY_PEN")
    if business_day > recheck_to:
        return answer(False, "LATE")
    existing: int | None = None
    if (scope == "bucket" and bucket is not None) or (
        scope == "batch" and purchase_batch_id is not None
    ):
        existing = (
            await db.execute(
                select(TickCheck.id)
                .where(
                    TickCheck.farm_id == farm_id,
                    TickCheck.voided_at.is_(None),
                    TickCheck.answer.in_(ref.RECHECKED_TICK_ANSWERS),
                    (
                        TickCheck.bucket == bucket
                        if scope == "bucket"
                        else TickCheck.purchase_batch_id == purchase_batch_id
                    ),
                    TickCheck.treated_on
                    >= treated_on - timedelta(days=ref.TICK_CHECK_SAME_TREATMENT_DAYS),
                    TickCheck.treated_on <= treated_on,
                    TickCheck.classes.has_any(array(list(classes), type_=String)),
                )
                .order_by(TickCheck.id)
                .limit(1)
            )
        ).scalar_one_or_none()
    # The goats that may be counted, also when a check of this treatment
    # already stands: a second tablet's COUNTED answer is kept as its own
    # check, judged by the same eligibility.
    by_id = {animal.id: animal for animal in animals}
    late: set[int] = {
        animal_id
        for animal_id in acaricide_ids
        if animal_id in by_id and by_id[animal_id].current_bucket in ref.SPOT_TREAT_ONLY_BUCKETS
    }
    females = [
        animal_id
        for animal_id in acaricide_ids
        if animal_id in by_id and by_id[animal_id].sex == "F" and animal_id not in late
    ]
    if females:
        gestation = await open_pregnancy_days(db, farm_id, females, treated_on)
        late |= {
            animal_id
            for animal_id, day in gestation.items()
            if day >= ref.SPOT_TREAT_ONLY_FROM_GESTATION_DAY
        }
        # quarantine-v2 round B, repairs 4 and 5: a doe the vet marked visibly
        # late pregnant at arrival is spot-treated too, whatever date the
        # seller's word gave her, until evidence ends the look (IR39).
        late |= {
            animal_id
            for animal_id, look in (await arrival_late_pregnant_looks(db, farm_id, females)).items()
            if look.live_on(treated_on)
        }
    recent = await _recent_acaricide_animals(
        db,
        farm_id,
        [animal_id for animal_id in acaricide_ids if animal_id not in late],
        start=treated_on - timedelta(days=ref.TICK_CHECK_RECENT_TREATMENT_DAYS),
        end=treated_on,
    )
    ineligible = tuple(
        (animal_id, "LATE_PREGNANT" if animal_id in late else "RECENTLY_TREATED")
        for animal_id in acaricide_ids
        if animal_id in late or animal_id in recent
    )
    eligible = tuple(
        animal_id
        for animal_id in acaricide_ids
        if animal_id not in late and animal_id not in recent
    )
    return answer(
        existing is None,
        "ASK" if existing is None else "SAME_TREATMENT",
        existing=int(existing) if existing is not None else None,
        count=min(ref.TICK_CHECK_GOATS, len(eligible)),
        eligible=eligible,
        ineligible=ineligible,
    )


def tick_check_refusal(problem: str, tags: Sequence[str]) -> ReasonedHTTPException:
    return ReasonedHTTPException(
        422,
        detail=TICK_CHECK_GOATS_DETAIL.format(problem=problem),
        reason=TICK_CHECK_GOATS_REASON,
        params={"problem": problem, "tags": list(tags)},
    )


def tick_window_refusal(start: date, end: date) -> ReasonedHTTPException:
    return ReasonedHTTPException(
        422,
        detail=TICK_RECHECK_WINDOW_DETAIL.format(start=start.isoformat(), end=end.isoformat()),
        reason=TICK_RECHECK_WINDOW_REASON,
        params={"from": start.isoformat(), "to": end.isoformat()},
    )


def validate_tick_check(
    ask: TickAsk | None, payload: TickCheckIn | None, tags: Mapping[int, str]
) -> TickCheckIn | None:
    """The answer the write stores, or a refusal (R14, R15). Not asked: a
    LATE answer is refused (no recheck is possible), a COUNTED answer sent
    anyway is kept as its own check (two tablets saving sets of one pen) and
    any other answer is ignored. Asked: an answer is required, and COUNTED
    names exactly ``count_goats`` of the eligible goats, each counted 1-999
    live adult ticks (the schema bounds the counts and refuses repeats)."""
    if ask is None:
        return None
    if ask.reason == "LATE":
        if payload is not None:
            raise tick_window_refusal(ask.recheck_from, ask.recheck_to)
        return None
    if ask.reason == "SPOT_ONLY_PEN":
        return None
    if payload is None:
        if not ask.asked:
            return None
        raise ReasonedHTTPException(
            422,
            detail=TICK_CHECK_REQUIRED_DETAIL,
            reason=TICK_CHECK_REQUIRED_REASON,
            params={"substances": list(ask.substances)},
        )
    if not ask.asked and payload.answer != "COUNTED":
        return None
    if payload.answer != "COUNTED":
        return payload
    marked = [item.animal_id for item in payload.marked]
    stranger = [animal_id for animal_id in marked if animal_id not in ask.acaricide_animal_ids]
    if stranger:
        raise tick_check_refusal("NOT_ON_RECORD", [tags.get(a, str(a)) for a in stranger])
    why = dict(ask.ineligible)
    for problem in ("LATE_PREGNANT", "RECENTLY_TREATED"):
        found = [animal_id for animal_id in marked if why.get(animal_id) == problem]
        if found:
            raise tick_check_refusal(problem, [tags.get(a, str(a)) for a in found])
    expected = min(ref.TICK_CHECK_GOATS, len(ask.eligible_animal_ids))
    if expected == 0 or len(marked) != expected:
        raise tick_check_refusal("TOO_FEW", [tags.get(a, str(a)) for a in marked])
    return payload


async def create_tick_check(
    db: AsyncSession,
    farm: Farm,
    user: User,
    ask: TickAsk,
    payload: TickCheckIn,
    events: Sequence[HealthEvent],
    *,
    bucket: str | None,
    batch: PurchaseBatch | None,
    tags: Mapping[int, str],
) -> TickCheck:
    """The check of a saved pen treatment (R16): its marked goats (each tied
    to its own row of the record) and, for COUNTED and NOT_COUNTED, the VET's
    SPRAYING recheck duty due on day 5, a form duty whose page is
    /health/tick-checks/{id}; a batch's duty names the batch in title_args
    (no batch link: it is no protocol step). Under the record's animal locks;
    no farm-wide read."""
    rechecked = payload.answer in ref.RECHECKED_TICK_ANSWERS
    check = TickCheck(
        farm_id=farm.id,
        entry_id=events[0].entry_id if events[0].entry_id is not None else events[0].id,
        bucket=bucket if batch is None else None,
        purchase_batch_id=batch.id if batch is not None else None,
        treated_on=ask.treated_on,
        substances=list(ask.substances),
        classes=list(ask.classes),
        answer=payload.answer,
        recheck_from=ask.recheck_from if rechecked else None,
        recheck_to=ask.recheck_to if rechecked else None,
        created_by_id=user.id,
    )
    db.add(check)
    await db.flush()
    row_of = {event.animal_id: event.id for event in events if event.animal_id is not None}
    for position, item in enumerate(payload.marked, start=1):
        db.add(
            TickCheckGoat(
                check_id=check.id,
                position=position,
                farm_id=farm.id,
                animal_id=item.animal_id,
                health_event_id=row_of[item.animal_id],
                ticks_before=item.ticks,
            )
        )
    if rechecked:
        marked_tags = [tags.get(item.animal_id, str(item.animal_id)) for item in payload.marked]
        shown = marked_tags[:TICK_TITLE_TAGS]
        pen = _pen_label(bucket if batch is None else None, batch.id if batch else None)
        counted = payload.answer == "COUNTED"
        window = f", between {ask.recheck_from.isoformat()} and {ask.recheck_to.isoformat()}"
        title = (
            fit_tags(
                f"Tick recheck ({pen}): count the live adult ticks again on ",
                shown,
                window,
            )
            if counted
            else (
                f"Tick recheck ({pen}): count the live adult ticks on the "
                f"{ref.TICK_CHECK_GOATS} goats with the most ticks{window}"
            )[:MAX_TASK_TITLE_LENGTH]
        )
        args: dict[str, object] = {
            "tags": shown,
            "more": len(marked_tags) - len(shown),
            "counted": counted,
            "from_date": ask.recheck_from.isoformat(),
            "to_date": ask.recheck_to.isoformat(),
            "check_id": check.id,
        }
        if batch is not None:
            args["batch"] = batch.id
        else:
            args["bucket"] = bucket
        task = await _add_task(
            db,
            farm.id,
            title,
            ask.recheck_from,
            TaskCategory.SPRAYING,
            title_key=TICK_RECHECK_KEY,
            title_args=args,
        )
        await db.flush()
        check.task_id = task.id
    await db.flush()
    return check


# ---------------------------------------------------------------------------
# The recheck
# ---------------------------------------------------------------------------
def of_the_quarantine(bucket: str | None, purchase_batch_id: int | None) -> bool:
    """Whether a check is the quarantine pen's or a batch's: its result may change
    what the shed's goats still need."""
    return bucket == Bucket.QUARANTINE.value or purchase_batch_id is not None


async def _locked_check(db: AsyncSession, farm: Farm, check_id: int) -> TickCheck:
    """The check, held. One of the quarantine pen, or of a batch, is settled after
    its write (api/health): the farm's ward comes before the check and its duties,
    as it does in the void of its treatment record (quarantine-v2 round B, R89)."""
    from .quarantine_steps import lock_quarantine

    place = (
        await db.execute(
            select(TickCheck.bucket, TickCheck.purchase_batch_id).where(
                TickCheck.id == check_id, TickCheck.farm_id == farm.id
            )
        )
    ).one_or_none()
    if place is not None and of_the_quarantine(*place):
        await lock_quarantine(db, farm.id)
    check = (
        await db.execute(
            select(TickCheck)
            .where(TickCheck.id == check_id, TickCheck.farm_id == farm.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if check is None:
        raise ReasonedHTTPException(404, detail=TICK_CHECK_NOT_FOUND_DETAIL)
    return check


async def _check_goats(db: AsyncSession, check_id: int) -> list[TickCheckGoat]:
    return list(
        (
            await db.execute(
                select(TickCheckGoat)
                .where(TickCheckGoat.check_id == check_id)
                .order_by(TickCheckGoat.position)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )


async def pickable_goats(
    db: AsyncSession, farm_id: int, check: TickCheck
) -> list[tuple[int, int, str]]:
    """The goats a NOT_COUNTED check's recount may pick: each ACTIVE animal
    of its entry's live rows giving an acaricide, as (animal id, its row's
    id, tag)."""
    rows = (
        await db.execute(
            select(HealthEvent.animal_id, HealthEvent.id, Animal.tag_number)
            .join(Animal, and_(Animal.id == HealthEvent.animal_id, Animal.farm_id == farm_id))
            .where(
                HealthEvent.farm_id == farm_id,
                HealthEvent.entry_id == check.entry_id,
                HealthEvent.substances.has_any(array(list(ref.ACARICIDES), type_=String)),
                Animal.status == AnimalStatus.ACTIVE.value,
                live_health_event(),
            )
            .order_by(HealthEvent.animal_id)
        )
    ).all()
    return [(int(animal_id), int(event_id), str(tag)) for animal_id, event_id, tag in rows]


async def _retreated(
    db: AsyncSession, farm_id: int, check: TickCheck, animal_ids: Sequence[int], counted_on: date
) -> bool:
    """Another live acaricide dose of a marked goat on a day in (treated_on,
    counted_on] (one statement): its recount no longer judges this drug."""
    if not animal_ids:
        return False
    first_day = func.coalesce(HealthEvent.dosed_on, HealthEvent.date)
    rows = (
        await db.execute(
            select(HealthEvent.date, HealthEvent.dosed_on, HealthEvent.course_days).where(
                HealthEvent.farm_id == farm_id,
                HealthEvent.animal_id.in_(sorted(set(animal_ids))),
                or_(HealthEvent.entry_id.is_(None), HealthEvent.entry_id != check.entry_id),
                first_day > check.treated_on - timedelta(days=ref.MAX_COURSE_DAYS),
                first_day <= counted_on,
                HealthEvent.substances.has_any(array(list(ref.ACARICIDES), type_=String)),
                live_health_event(),
            )
        )
    ).all()
    for day, dosed_on, course in rows:
        first = dosed_on or day
        last = ref.last_dose_day(day, dosed_on, course)
        if any(check.treated_on < dose_day <= counted_on for dose_day in _dose_days(first, last)):
            return True
    return False


async def _departed(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], counted_on: date
) -> set[int]:
    """The animals that left the herd on or before ``counted_on``."""
    if not animal_ids:
        return set()
    rows = (
        await db.execute(
            select(Animal.id, Animal.status, Animal.status_date).where(
                Animal.farm_id == farm_id, Animal.id.in_(sorted(set(animal_ids)))
            )
        )
    ).all()
    return {
        int(animal_id)
        for animal_id, status, status_date in rows
        if status != AnimalStatus.ACTIVE.value
        and (status_date is None or status_date <= counted_on)
    }


async def _amitraz_on_list(db: AsyncSession, farm_id: int) -> bool:
    found = (
        await db.execute(
            select(MedicineProduct.id)
            .join(
                MedicineProductSubstance,
                and_(
                    MedicineProductSubstance.farm_id == MedicineProduct.farm_id,
                    MedicineProductSubstance.product_id == MedicineProduct.id,
                ),
            )
            .where(
                MedicineProduct.farm_id == farm_id,
                MedicineProduct.archived_at.is_(None),
                MedicineProduct.kind == "MEDICINE",
                MedicineProductSubstance.substance.in_(list(ref.FORMAMIDINES)),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return found is not None


# Where a re-treat goes: a pen, or a purchase batch.
type Place = tuple[str | None, int | None]


async def _retreat_places(
    db: AsyncSession, farm_id: int, check: TickCheck
) -> tuple[bool, list[Place]]:
    """Where a FAILED check's re-treat goes (R19): whether goats of it are still in
    the quarantine shed, whose own duty asks it (services/shed_retreat), and the
    other places, as (bucket, batch) pairs.

    A herd pen's check re-treats its pen. The quarantine pen's or a batch's
    follows the goats its record treated: the shed while any of them is there,
    and each pen the others are in now (released on day 45, or taken out by the
    owner's correction): one statement over the record's live acaricide rows
    and their ACTIVE goats. A late-pregnant or kidding pen is never
    re-treated whole (spot treatment only, as no pen check is asked there).
    With no goat left where a record can reach it, the duty names their batch:
    never the quarantine pen, where by then another load may stand. With no goat
    of a batch left at all it names the pen, as before. Pens are in code order, so
    the duties' order is stable."""
    shed = Bucket.QUARANTINE.value
    if check.purchase_batch_id is None and check.bucket != shed:
        return False, [(check.bucket, None)]
    stand = (
        await db.execute(
            select(Animal.current_bucket, Animal.purchase_batch_id)
            .distinct()
            .join(
                HealthEvent,
                and_(HealthEvent.animal_id == Animal.id, HealthEvent.farm_id == farm_id),
            )
            .where(
                Animal.farm_id == farm_id,
                Animal.status == AnimalStatus.ACTIVE.value,
                HealthEvent.entry_id == check.entry_id,
                HealthEvent.substances.has_any(array(list(ref.ACARICIDES), type_=String)),
                live_health_event(),
            )
        )
    ).all()
    buckets = {str(bucket) for bucket, _batch in stand}
    places: list[Place] = [
        (bucket, None) for bucket in sorted(buckets - {shed} - set(ref.SPOT_TREAT_ONLY_BUCKETS))
    ]
    if shed in buckets:
        return True, places
    if places or check.purchase_batch_id is not None:
        return False, places or [(None, check.purchase_batch_id)]
    batches = sorted({int(batch) for _bucket, batch in stand if batch is not None})
    return False, [(None, batch) for batch in batches] or [(shed, None)]


def retreat_words(
    check: TickCheck,
    bucket: str | None,
    batch_id: int | None,
    drug: ref.TickDrug,
    on: date,
    *,
    left_out: Sequence[Mapping[str, object]] = (),
    released: bool = False,
) -> tuple[str, dict[str, object]]:
    """A re-treat duty's English title and arguments (``on``: the day the ticks were
    found alive). It names its pen or batch in title_args only: a tick duty is no
    step of a quarantine protocol (Task.purchase_batch_id), so it never holds the
    release. ``left_out``: the goats there that somebody left out of the
    treatment, who stay out of this one (``released``: a batch's, none of them in
    the shed any more, so no pen's form lists the others)."""
    args: dict[str, object] = {
        "failed": list(check.substances),
        "date": on.isoformat(),
        "next": drug,
        "check_id": check.id,
    }
    if batch_id is not None:
        args["batch"] = batch_id
    else:
        args["bucket"] = bucket
    title = (
        f"Re-treat {_pen_label(bucket, batch_id)} for ticks now: ticks survived "
        f"{', '.join(check.substances)} on {on.isoformat()}; use {TICK_NEXT_DRUG_TEXT[drug]} by "
        "its label, test-dip 5 to 10 goats first and count before you treat"
    )[:MAX_TASK_TITLE_LENGTH]
    if left_out:
        args["left_out"] = [dict(row) for row in left_out]
        if released and batch_id is not None:
            args["released"] = True
        tags = [str(row.get("tag") or "") for row in left_out]
        named = fit_tags(f"{title}{QUARANTINE_LEAVE_OUT_CLAUSE}: ", tags, "")
        title = named if named.startswith(f"{title}{QUARANTINE_LEAVE_OUT_CLAUSE}: ") else title
    return title, args


async def add_retreat_duty(
    db: AsyncSession,
    farm_id: int,
    check: TickCheck,
    bucket: str | None,
    batch_id: int | None,
    drug: ref.TickDrug,
    *,
    on: date,
    due: date,
    left_out: Sequence[Mapping[str, object]] = (),
    released: bool = False,
) -> Task:
    """A FAILED check's re-treat duty for one pen or batch (R19)."""
    title, args = retreat_words(
        check, bucket, batch_id, drug, on, left_out=left_out, released=released
    )
    made = await _add_task(
        db,
        farm_id,
        title,
        due,
        TaskCategory.SPRAYING,
        title_key=TICK_RETREAT_KEY,
        title_args=args,
    )
    await db.flush()
    return made


async def retreat_goats(db: AsyncSession, duty: Task, day: date) -> list[int]:
    """The goats a re-treat duty is for: those in its pen (a batch's: its own in the
    quarantine shed, and the kids born there to them), less those left out of it,
    and less any treated within 14 days by a dose the ticks did not survive."""
    from .quarantine_treatments import EARLY_REPEAT_DAYS, qualifying_doses

    args = duty.title_args or {}
    batch_id = args.get("batch")
    pen = Bucket.QUARANTINE.value if batch_id is not None else str(args.get("bucket"))
    there = [
        Animal.farm_id == duty.farm_id,
        Animal.status == AnimalStatus.ACTIVE.value,
        Animal.current_bucket == pen,
    ]
    if batch_id is not None:
        own = aliased(Animal)
        dams = select(own.id).where(own.farm_id == duty.farm_id, own.purchase_batch_id == batch_id)
        there.append(or_(Animal.purchase_batch_id == batch_id, Animal.dam_id.in_(dams)))
    out = {
        row["animal_id"]
        for row in args.get("left_out") or []
        if "again_on" not in row or date.fromisoformat(row["again_on"]) > day
    }
    goats = [
        int(goat)
        for goat in (
            await db.execute(select(Animal.id).where(*there).order_by(Animal.id))
        ).scalars()
        if goat not in out
    ]
    since = day - timedelta(days=EARLY_REPEAT_DAYS - 1)
    treated = await qualifying_doses(db, duty.farm_id, goats, ref.ACARICIDES, since=since)
    return [goat for goat in goats if goat not in treated]


async def _left_out_there(
    db: AsyncSession, farm_id: int, check: TickCheck, places: Sequence[Place], day: date
) -> dict[Place, list[dict[str, object]]]:
    """{pen or batch: the goats of it now that somebody left out of the quarantine's
    treatment that failed}: released since, they stay out of the one given again
    (quarantine-v2 round B, repair 7). A word older than the 14 days between two
    treatments was about the one before."""
    from .leave_outs import standing_words
    from .quarantine_treatments import EARLY_REPEAT_DAYS

    if not places or not of_the_quarantine(check.bucket, check.purchase_batch_id):
        return {}
    pens = [bucket for bucket, batch in places if batch is None]
    batches = [batch for _bucket, batch in places if batch is not None]
    goats = {
        goat.id: goat
        for goat in (
            await db.execute(
                select(Animal).where(
                    Animal.farm_id == farm_id,
                    Animal.status == AnimalStatus.ACTIVE.value,
                    or_(Animal.current_bucket.in_(pens), Animal.purchase_batch_id.in_(batches)),
                )
            )
        ).scalars()
    }
    found: dict[Place, list[dict[str, object]]] = {}
    for word in await standing_words(
        db, farm_id, list(goats.values()), day=day, gives=ref.ACARICIDES
    ):
        if word.on <= check.treated_on - timedelta(days=EARLY_REPEAT_DAYS):
            continue
        row: dict[str, object] = {
            "animal_id": word.animal_id,
            "tag": word.tag[:50],
            "reason": word.reason,
            "on": word.on.isoformat(),
        }
        if word.again_on is not None:
            row["again_on"] = word.again_on.isoformat()
        goat = goats[word.animal_id]
        batch = goat.purchase_batch_id if goat.purchase_batch_id in batches else None
        found.setdefault((None if batch else goat.current_bucket, batch), []).append(row)
    return found


async def failure_follow_ups(db: AsyncSession, farm: Farm, check: TickCheck, on: date) -> None:
    """A FAILED recheck (R19): re-treat the pen now with the next drug, and, when
    that is amitraz and no active product on the farm's list holds it, the owner
    buys it. The goats of the quarantine pen, or of a batch, are re-treated where
    they are (_retreat_places): those in the shed were asked for by the settle
    step just before (api/health), so only the pens the others are in get a duty."""
    drug = tick_drug_of(await farm_tick_failures(db, farm.id))
    _in_the_shed, places = await _retreat_places(db, farm.id, check)
    left = await _left_out_there(db, farm.id, check, places, on)
    for bucket, batch_id in places:
        await add_retreat_duty(
            db,
            farm.id,
            check,
            bucket,
            batch_id,
            drug,
            on=on,
            due=on,
            left_out=left.get((bucket, batch_id), ()),
            released=True,
        )
    if drug == "AMITRAZ" and not await _amitraz_on_list(db, farm.id):
        await _add_task(
            db,
            farm.id,
            (
                "Buy amitraz and add it on the Medicines page: ticks survived "
                f"{', '.join(check.substances)} on this farm on {on.isoformat()}"
            )[:MAX_TASK_TITLE_LENGTH],
            on,
            TaskCategory.OTHER,
            title_key=BUY_TICK_DRUG_KEY,
            title_args={
                "failed": list(check.substances),
                "date": on.isoformat(),
                "check_id": check.id,
            },
        )
    await db.flush()


async def _judge(
    db: AsyncSession,
    farm: Farm,
    user: User,
    check: TickCheck,
    payload: TickRecheckIn,
    tags: Mapping[int, str],
) -> None:
    """Apply one recount to ``check`` (R17): the window, the goats, the
    verdict, and the result stored (a FAILED one's follow-ups created; those of a
    check of the quarantine once its shed is settled, api/health)."""
    business_day = today(farm.timezone)
    counted_on = payload.counted_on or business_day
    if check.recheck_from is None or check.recheck_to is None:
        raise lifecycle_conflict(detail=TICK_RECHECK_NONE_DETAIL)
    if not (check.recheck_from <= counted_on <= check.recheck_to) or counted_on > business_day:
        raise tick_window_refusal(check.recheck_from, check.recheck_to)
    goats = await _check_goats(db, check.id)
    sent = {item.animal_id: item.ticks for item in payload.goats}
    if check.answer == "COUNTED":
        marked = [goat.animal_id for goat in goats]
        extra = [animal_id for animal_id in sent if animal_id not in marked]
        if extra:
            raise tick_check_refusal("NOT_MARKED", [tags.get(a, str(a)) for a in extra])
        absent = [animal_id for animal_id in marked if animal_id not in sent]
        if absent:
            raise tick_check_refusal("MISSING", [tags.get(a, str(a)) for a in absent])
    else:
        pickable = {
            animal_id: event_id
            for animal_id, event_id, _tag in await pickable_goats(db, farm.id, check)
        }
        extra = [animal_id for animal_id in sent if animal_id not in pickable]
        if extra:
            raise tick_check_refusal("NOT_MARKED", [tags.get(a, str(a)) for a in extra])
        for goat in goats:
            await db.delete(goat)
        await db.flush()
        goats = []
        for position, animal_id in enumerate(sent, start=1):
            goat = TickCheckGoat(
                check_id=check.id,
                position=position,
                farm_id=farm.id,
                animal_id=animal_id,
                health_event_id=pickable[animal_id],
            )
            db.add(goat)
            goats.append(goat)
        await db.flush()
    departed = await _departed(db, farm.id, [goat.animal_id for goat in goats], counted_on)
    counted_departed = [a for a in departed if sent.get(a) is not None]
    if counted_departed:
        raise tick_check_refusal("DEPARTED", [tags.get(a, str(a)) for a in counted_departed])
    retreated = await _retreated(db, farm.id, check, [goat.animal_id for goat in goats], counted_on)
    verdict = ref.tick_verdict(
        check.answer,
        [
            ref.TickGoatCount(
                before=goat.ticks_before,
                after=sent.get(goat.animal_id),
                departed=goat.animal_id in departed,
            )
            for goat in goats
        ],
        retreated=retreated,
        failure_confirmed=payload.failure_confirmed,
        application_ok=bool(payload.application_ok),
    )
    if verdict.result == "CONFIRM":
        counted = [goat for goat in goats if goat.animal_id not in departed]
        raise lifecycle_conflict(
            detail=TICK_FAILURE_CONFIRM_DETAIL,
            reason=TICK_FAILURE_CONFIRM_REASON,
            params={
                "efficacy_percent": float(verdict.efficacy or Decimal(0)),
                "ticks_before": sum(goat.ticks_before or 0 for goat in counted),
                "ticks_after": sum(sent.get(goat.animal_id) or 0 for goat in counted),
            },
        )
    for goat in goats:
        goat.departed = goat.animal_id in departed
        goat.ticks_after = None if goat.departed else sent.get(goat.animal_id)
    check.result = verdict.result
    check.unclear_reason = verdict.reason
    check.efficacy_percent = verdict.efficacy
    check.counted_on = counted_on
    check.application_ok = payload.application_ok if payload.failure_confirmed else None
    check.rechecked_at = utcnow()
    check.rechecked_by_id = user.id
    await db.flush()
    if verdict.result == "FAILED" and not of_the_quarantine(check.bucket, check.purchase_batch_id):
        await failure_follow_ups(db, farm, check, business_day)


async def record_tick_recheck(
    db: AsyncSession,
    farm: Farm,
    user: User,
    check_id: int,
    payload: TickRecheckIn,
    *,
    may_close: Callable[[Task], Awaitable[bool]],
) -> TickCheck:
    """POST /api/health/tick-checks/{id}/recheck (R17). Locks the farm's
    manual-duty queue (a failure creates duties), the check (the quarantine
    pen's after the ward), then its duty;
    the duty-assignment rule (``may_close``: visible_to) decides who may
    close it. Refused: another farm's check (404), a voided, judged or
    uncounted-answer check, or a duty no longer pending (409), a day outside
    the window (422)."""
    await lock_manual_task_queue(db, farm)
    check = await _locked_check(db, farm, check_id)
    if check.voided_at is not None:
        raise lifecycle_conflict(detail=TICK_CHECK_VOIDED_DETAIL)
    if check.answer not in ref.RECHECKED_TICK_ANSWERS:
        raise lifecycle_conflict(detail=TICK_RECHECK_NONE_DETAIL)
    if check.result is not None:
        raise lifecycle_conflict(detail=TICK_RECHECK_DONE_DETAIL)
    task = (
        (
            await db.execute(
                select(Task)
                .where(Task.id == check.task_id, Task.farm_id == farm.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if check.task_id is not None
        else None
    )
    if task is None or task.status != TaskStatus.PENDING.value:
        raise lifecycle_conflict(detail=TICK_RECHECK_DUTY_CLOSED_DETAIL)
    if not await may_close(task):
        raise ReasonedHTTPException(403, detail=TICK_RECHECK_NOT_ASSIGNED_DETAIL)
    tags = await _tags(db, farm.id, [item.animal_id for item in payload.goats])
    await _judge(db, farm, user, check, payload, tags)
    await complete_task(db, task, user)
    return check


async def _tags(db: AsyncSession, farm_id: int, animal_ids: Iterable[int]) -> dict[int, str]:
    ids = sorted(set(animal_ids))
    if not ids:
        return {}
    return {
        int(animal_id): str(tag)
        for animal_id, tag in (
            await db.execute(
                select(Animal.id, Animal.tag_number).where(
                    Animal.farm_id == farm_id, Animal.id.in_(ids)
                )
            )
        ).all()
    }


async def _pending_follow_ups(
    db: AsyncSession, farm_id: int, check_ids: Sequence[int]
) -> list[int]:
    """The PENDING re-treat and buy duties FAILED rechecks of ``check_ids``
    created, by id."""
    if not check_ids:
        return []
    rows = (
        await db.execute(
            select(Task.id, Task.title_args).where(
                Task.farm_id == farm_id,
                Task.status == TaskStatus.PENDING.value,
                Task.title_key.in_(TICK_FOLLOW_UP_KEYS),
            )
        )
    ).all()
    wanted = set(check_ids)
    return sorted(
        int(task_id)
        for task_id, args in rows
        if isinstance(args, dict) and args.get("check_id") in wanted
    )


async def _lock_tasks(db: AsyncSession, farm_id: int, task_ids: Sequence[int]) -> list[Task]:
    if not task_ids:
        return []
    return list(
        (
            await db.execute(
                select(Task)
                .where(Task.farm_id == farm_id, Task.id.in_(sorted(set(task_ids))))
                .order_by(Task.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )


async def void_tick_recheck(
    db: AsyncSession,
    farm: Farm,
    user: User,
    check_id: int,
    reason: str,
    replacement: TickRecheckIn | None,
) -> TickCheck:
    """POST /api/health/tick-checks/{id}/recheck/void (R20): the owner, or
    whoever saved the recheck on the same farm day, voids a COUNTED check's
    recorded result with a reason. The old result, counts, count day and
    application answer go to tick_check_audit (append-only), the result is
    cleared, the PENDING re-treat and buy duties it created are skipped, and
    a replacement recount is judged at once by the same rules. The treatment
    record and its hold are never touched."""
    await lock_manual_task_queue(db, farm)
    check = await _locked_check(db, farm, check_id)
    if check.answer != "COUNTED":
        raise lifecycle_conflict(detail=TICK_RECHECK_VOID_COUNTED_ONLY_DETAIL)
    if check.voided_at is not None:
        raise lifecycle_conflict(detail=TICK_CHECK_VOIDED_DETAIL)
    if check.result is None:
        raise lifecycle_conflict(detail=TICK_RECHECK_VOID_NOTHING_DETAIL)
    business_day = today(farm.timezone)
    same_day_rechecker = (
        check.rechecked_by_id == user.id
        and check.rechecked_at is not None
        and business_date(check.rechecked_at, farm.timezone) == business_day
    )
    if farm.owner_id != user.id and not same_day_rechecker:
        raise ReasonedHTTPException(403, detail=TICK_RECHECK_VOID_DENIED_DETAIL)
    goats = await _check_goats(db, check.id)
    db.add(
        TickCheckAudit(
            farm_id=farm.id,
            check_id=check.id,
            action="VOID_RECHECK",
            old_values={
                "result": check.result,
                "unclear_reason": check.unclear_reason,
                "efficacy_percent": (
                    float(check.efficacy_percent) if check.efficacy_percent is not None else None
                ),
                "counted_on": check.counted_on.isoformat() if check.counted_on else None,
                "application_ok": check.application_ok,
                "rechecked_by_id": check.rechecked_by_id,
                "goats": [
                    {
                        "animal_id": goat.animal_id,
                        "ticks_after": goat.ticks_after,
                        "departed": goat.departed,
                    }
                    for goat in goats
                ],
            },
            reason=reason,
            actor_id=user.id,
        )
    )
    for task in await _lock_tasks(db, farm.id, await _pending_follow_ups(db, farm.id, [check.id])):
        await skip_task(db, task, user, TICK_RECHECK_VOIDED_REASON)
    for goat in goats:
        goat.ticks_after = None
        goat.departed = False
    check.result = None
    check.unclear_reason = None
    check.efficacy_percent = None
    check.counted_on = None
    check.application_ok = None
    check.rechecked_at = None
    check.rechecked_by_id = None
    await db.flush()
    if replacement is not None:
        tags = await _tags(db, farm.id, [item.animal_id for item in replacement.goats])
        await _judge(db, farm, user, check, replacement, tags)
    return check


# ---------------------------------------------------------------------------
# The record void's hand-off (services/health_void)
# ---------------------------------------------------------------------------
@dataclass
class TickVoidPlan:
    """What a record void will do to the entry's tick checks: the checks
    locked, and the PENDING duties to lock with the void's other duties."""

    checks: list[TickCheck]
    duty_ids: list[int]


async def plan_entry_tick_checks(
    db: AsyncSession, farm_id: int, entry_ids: Sequence[int]
) -> TickVoidPlan:
    """The entries' live tick checks, locked in ascending id (after the
    records), and their PENDING recheck, re-treat and buy duties (locked by
    the caller in its one ascending task pass)."""
    if not entry_ids:
        return TickVoidPlan([], [])
    checks = list(
        (
            await db.execute(
                select(TickCheck)
                .where(
                    TickCheck.farm_id == farm_id,
                    TickCheck.entry_id.in_(sorted(set(entry_ids))),
                    TickCheck.voided_at.is_(None),
                )
                .order_by(TickCheck.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )
    duty_ids = [check.task_id for check in checks if check.task_id is not None]
    duty_ids += await _pending_follow_ups(db, farm_id, [check.id for check in checks])
    return TickVoidPlan(checks, sorted(set(duty_ids)))


async def void_entry_tick_checks(
    db: AsyncSession,
    farm: Farm,
    user: User,
    plan: TickVoidPlan,
    voided_event_ids: Sequence[int],
    locked: Mapping[int, Task],
    business_day: date,
) -> tuple[list[int], list[int]]:
    """After the records are voided (R21): a check whose marked goat's row
    was voided, or whose entry has no live acaricide row left, is voided, and
    its PENDING recheck, re-treat and buy duties are skipped. Returns (the
    checks voided, the duties closed)."""
    if not plan.checks:
        return [], []
    voided_rows = set(voided_event_ids)
    goats = (
        await db.execute(
            select(TickCheckGoat.check_id, TickCheckGoat.health_event_id).where(
                TickCheckGoat.check_id.in_([check.id for check in plan.checks])
            )
        )
    ).all()
    marked_voided = {int(check_id) for check_id, event_id in goats if event_id in voided_rows}
    live_entries = set(
        (
            await db.execute(
                select(HealthEvent.entry_id)
                .where(
                    HealthEvent.farm_id == farm.id,
                    HealthEvent.entry_id.in_(sorted({check.entry_id for check in plan.checks})),
                    HealthEvent.substances.has_any(array(list(ref.ACARICIDES), type_=String)),
                    live_health_event(),
                )
                .distinct()
            )
        ).scalars()
    )
    voided_checks: list[int] = []
    closed: list[int] = []
    stamp = utcnow()
    follow_ups = await _pending_follow_ups(db, farm.id, [check.id for check in plan.checks])
    for check in plan.checks:
        if check.id not in marked_voided and check.entry_id in live_entries:
            continue
        check.voided_at = stamp
        check.void_reason = TICK_CHECK_VOIDED_REASON
        voided_checks.append(check.id)
        duty_ids = [check.task_id] if check.task_id is not None else []
        duty_ids += [
            task_id
            for task_id in follow_ups
            if task_id in locked and locked[task_id].title_args.get("check_id") == check.id
        ]
        for task_id in sorted(set(duty_ids)):
            task = locked.get(task_id)
            if task is None or task.status != TaskStatus.PENDING.value:
                continue
            await skip_task(db, task, user, TICK_CHECK_VOIDED_REASON, reference_date=business_day)
            closed.append(task.id)
    await db.flush()
    return voided_checks, closed


# ---------------------------------------------------------------------------
# Readers (the list and the detail)
# ---------------------------------------------------------------------------
def recheck_window(check: TickCheck, business_day: date) -> str:
    if check.recheck_from is None or check.recheck_to is None:
        return "NONE"
    if business_day < check.recheck_from:
        return "NOT_YET"
    if business_day > check.recheck_to:
        return "CLOSED"
    return "OPEN"


async def check_tasks(
    db: AsyncSession, farm_id: int, check: TickCheck
) -> tuple[Task | None, list[int]]:
    """The check's recheck duty and the follow-ups of a FAILED result (any
    status), by id: those it created, and the quarantine shed's own skin
    treatment that asks its goats again (its ``sources`` name the check)."""
    task = await db.get(Task, check.task_id) if check.task_id is not None else None
    follow_ups = (
        await db.execute(
            select(Task.id)
            .where(
                Task.farm_id == farm_id,
                or_(
                    and_(
                        Task.title_key.in_(TICK_FOLLOW_UP_KEYS),
                        Task.title_args["check_id"].as_integer() == check.id,
                    ),
                    Task.title_args["sources"].contains([f"tick:{check.id}"]),
                ),
            )
            .order_by(Task.id)
        )
    ).scalars()
    return task, [int(task_id) for task_id in follow_ups]


async def check_goat_rows(
    db: AsyncSession, farm_id: int, check_id: int
) -> list[tuple[TickCheckGoat, str, str]]:
    """The check's marked goats with each animal's tag and status."""
    rows = (
        await db.execute(
            select(TickCheckGoat, Animal.tag_number, Animal.status)
            .join(Animal, and_(Animal.id == TickCheckGoat.animal_id, Animal.farm_id == farm_id))
            .where(TickCheckGoat.check_id == check_id)
            .order_by(TickCheckGoat.position)
        )
    ).all()
    return [(goat, str(tag), str(status)) for goat, tag, status in rows]


async def check_audit(db: AsyncSession, check_id: int) -> list[TickCheckAudit]:
    return list(
        (
            await db.execute(
                select(TickCheckAudit)
                .where(TickCheckAudit.check_id == check_id)
                .order_by(TickCheckAudit.id)
            )
        ).scalars()
    )
