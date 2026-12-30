"""Void a wrong health record (hfu-09).

A health record is append-only: a wrong one is voided, never edited or
deleted (POST /api/health/events/{event_id}/void). It stays in the log,
struck through, and every dose, withdrawal and chronology reader ignores it
(models.health.live_health_event, checked statement by statement by
tests/test_health_void_readers.py).

The one rule. After a void, whether goat A still needs programme P, and
whether some duty already asks her, has exactly one answer, given by the
same code the duties use to stop asking:

* evidence: services.health.record_programme_names decides which programmes
  a record is a dose of (a combined "ET + TT" counts for both, a pre-kidding
  dose for its course, ET and TT since hfu-08), read through
  load_dose_evidence;
* standing: services.health_rounds.catch_up_pair_standing decides whether A
  owes P on a day, by her own schedule (the schedule rule) or, for a dose a
  CLOSED herd round lost, also as that round judged her on the day it took
  her in (the herd rule, anchored on that day);
* askers: an open herd round (owed_by_another_round_clause), a pending duty
  of her batch's quarantine protocol that will dose her
  (owed_by_batch_protocol_ids), or, for a colostrally unprotected kid below
  ET's valid window, its pending 7-day ET duty (kidding-litter-and-colostrum,
  register Q6: services/kidding.early_et_void_standing).

The void decides with them on its business day, and the catch-up round it
issues credits with them (precredit_void_catch_up_coverage) under the same
rule and anchor, stored per component in its server-owned args. So a right
dose recorded before or after the void, with its true date and however it was
typed, leaves the same asks.

In one transaction (decide_void_doses' ladder, per evidenced pair):

* **Rounds.** Every coverage row citing a voided record is removed, and so is
  a PENDING round's pre-credit that leaned on it (a pen entered twice, the
  older copy voided: the newer copy may now be a lone dose past its booster
  date), re-checked by the round's own rule. An open round then re-credits
  the animals that lost coverage from their live records by its own rule,
  and from a live same-day twin of the voided record (a duplicate entry):
  for the round's own dose whatever the twin's linkage, for a pre-credit
  when that rule, counting the twin as the dose, admits it. Closed rounds
  keep their status, as history.
* **Asking again (vaccines).** A pair a live same-day twin covers (for a
  programme that never repeats, or a vaccine on no programme), that an open
  round or a pending protocol duty asks, that is not due yet for her age,
  or that she does not owe, asks nothing. Otherwise it is reported unasked
  (EXCLUDED by a round's vet exclusion, QUARANTINE for a vaccine her batch's
  protocol never gives, NOT_ASKED_AGAIN for deworming and course-only or
  unnamed vaccines, ASK_AGAIN_OFF when the user unticked it, OVER_LIMIT past
  a round's size), or put on a herd-level catch-up round due today, one per
  distinct set of (programme, rule, anchor) its animals owe.
* **ET vet checks.** A pending vet check naming an ET dose that no longer
  stands is closed, and the pre-kidding duties' ET clause is refreshed.
* **A kid's early ET (register Q6).** A kid's quarantine booster duty whose
  first dose was voided is skipped by the voiding user and, when a live copy
  of that first dose stands (under 14 days from it, with its dated booster),
  re-created from that copy, whatever ``ask_again`` says: the course stands,
  only its duty moves. A colostrally unprotected kid below ET's valid window
  left with no live ET dose is owed its 7-day ET: with ``ask_again`` its
  kid_early_et duty is issued again (due the later of its 7th day and the
  void's day), unticked it is reported ASK_AGAIN_OFF, never AGE. Neither
  duty is listed in the void's response.
* **Withdrawal.** Nothing to write: the sale guards stop seeing the record.
* **Suspected disease.** The restriction the record placed stays, with its
  PLACED action; clearing it is still the explicit clearance route.
* **Tick checks and prescriptions (medicine-fu-01).** A tick check whose
  marked goat's row is voided, or whose entry has no live acaricide row
  left, is voided, and its pending recheck, re-treat and buy duties are
  skipped (the farm's tick drug follows, reported before and after); the
  entry's pending prescription review is skipped once no live record of it
  lacks its prescription.
* **Ledger.** A submission's expense is one HEALTH_EVENT transaction
  (source_id = the entry's first record). When the entry's live records
  still add up to it, it is voided and, while live records still carry a
  cost, replaced by a correction for their sum. Otherwise it is left alone.

No commit and no alert here: POST /void-preview runs this same code and rolls
it back.

Lock order (the caller): the farm's manual-duty queue mutex first when a
catch-up round may be created, then the records' ANIMAL rows in ascending id,
then the records themselves. This module then locks the entry's tick checks
(ascending id) and, in one ascending-id pass, the round TASK rows that held
their coverage or a credit they primed and, for a voided ET dose, the
animals' pending pre-kidding duties, ET vet checks and kidding vaccine duties
(services/kidding.pending_kidding_dose_task_ids), and the tick checks'
pending duties and the entry's prescription reviews (medicine-fu-01); and
last the ledger row. A re-pointed
booster duty and a re-issued 7-day ET duty are plain system inserts after
that.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import ColumnElement, and_, delete, func, insert, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased

from ..models import (
    MAX_BATCH_COUNT,
    MAX_TASK_TITLE_LENGTH,
    Animal,
    AnimalStatus,
    ExclusionKind,
    Farm,
    HealthEvent,
    HealthEventType,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
    TaskCategory,
    TaskStatus,
    Transaction,
    User,
    VaccineTemplate,
    live_health_event,
)
from ..utils import business_date, money, utcnow
from ._common import _add_task
from .breeding import (
    ET_REPEAT_VET_CHECK_TITLE_KEY,
    pending_pre_kidding_task_ids,
    refresh_pre_kidding_et_clauses,
)
from .health import (
    ET_TEMPLATE,
    VOID_CATCH_UP_ROUND_KEY,
    _health_transaction_note,
    _words,
    dose_gives_et,
    et_dose_dates,
    is_owed_session_round,
    is_void_catch_up_round,
    is_young_stock_round,
    load_dose_evidence,
    record_programme_names,
    record_programmes,
    schedule_standing,
)
from .health_rounds import (
    ENDING_EXCLUSION_KINDS,
    LEFT_THE_HERD_REASON,
    CatchUpRule,
    batch_protocol_gives_ids,
    catch_up_pair_standing,
    credited_dose_ids,
    ensure_round_snapshot,
    excluded_by_open_round_clause,
    is_herd_round,
    owed_by_another_round_clause,
    owed_by_batch_protocol_ids,
    owed_doses,
    precredit_round_coverage,
    round_cohort_for_task,
    round_cohort_has_members,
    round_is_complete,
    settled_components,
    void_catch_up_of,
)
from .kidding import (
    early_et_void_standing,
    orphaned_kid_early_et_boosters,
    pending_kidding_dose_task_ids,
    reissue_kid_early_et_duty,
    schedule_kid_early_et_booster,
)
from .tasks import complete_task, skip_task
from .tick_checks import farm_tick_drug_for, plan_entry_tick_checks, void_entry_tick_checks
from .vaccine_course import BOOSTER_COUNT_MIN_DAYS

VOID_CATCH_UP_TITLE = "Catch-up after a voided record: {components} — listed animals only"
LEDGER_VOID_REASON = "Health record voided: {reason}"
ET_VET_CHECK_VOIDED_REASON = "One of the two ET doses this check names was voided"
# kidding-litter-and-colostrum (register Q6): a kid's quarantine booster duty
# whose first dose a void took away.
KID_EARLY_ET_BOOSTER_VOIDED_REASON = "Its first ET dose was voided"
# medicine-fu-01: the entry's prescription review once no live record of it
# lacks its prescription.
PRESCRIPTION_REVIEW_VOIDED_REASON = "The record without a prescription was voided"
PRESCRIPTION_REVIEW_KEY = "prescription_review"
# transactions.void_reason is varchar(255); the prefix plus a 255-character
# reason would not fit.
_MAX_VOID_REASON = 255
_DOSE_TYPES = (HealthEventType.VACCINE.value, HealthEventType.DEWORMING.value)

UnaskReason = Literal[
    "ASK_AGAIN_OFF", "NOT_ASKED_AGAIN", "EXCLUDED", "QUARANTINE", "AGE", "OVER_LIMIT"
]


@dataclass(frozen=True)
class UnaskedDose:
    """A dose a void took away that no duty asks for now, and why."""

    animal_id: int
    animal_tag: str
    component: str
    reason: UnaskReason


@dataclass
class CatchUp:
    """One catch-up round a void issued."""

    task: Task
    components: list[str]
    herd_components: list[str]
    herd_anchors: dict[str, str]
    animal_ids: list[int]


@dataclass(frozen=True)
class ClosedDuty:
    """An ET vet check the void closed."""

    task_id: int
    animal_id: int
    animal_tag: str


@dataclass(frozen=True)
class QuarantineAsk:
    """A quarantine duty that asks for these goats because of the void."""

    task: Task
    animal_ids: tuple[int, ...]


@dataclass
class HealthVoidOutcome:
    voided: list[HealthEvent]
    catch_ups: list[CatchUp] = field(default_factory=list)
    unasked: list[UnaskedDose] = field(default_factory=list)
    # The same lines had ask_again been unticked (the dialog's preview).
    unasked_without_ask_again: list[UnaskedDose] = field(default_factory=list)
    vet_checks_closed: list[ClosedDuty] = field(default_factory=list)
    restriction_kept_animal_ids: list[int] = field(default_factory=list)
    ledger_adjusted: bool = False
    # Live records left in the entry after the void (None: no entry).
    entry_live_count: int | None = None
    # medicine-fu-01: the tick checks voided, their duties skipped, the
    # entry's prescription reviews skipped, and the farm's tick drug before
    # and after (None when no tick check was voided).
    tick_checks_voided: list[int] = field(default_factory=list)
    tick_duties_closed: list[int] = field(default_factory=list)
    prescription_reviews_closed: list[int] = field(default_factory=list)
    tick_drug_before: str | None = None
    tick_drug_after: str | None = None
    # quarantine-v2 round B, repair 5 (IR26): the quarantine duties that ask
    # for these goats since the void.
    quarantine_asks: list[QuarantineAsk] = field(default_factory=list)


@dataclass(frozen=True)
class _LostCoverage:
    """A coverage row the void removed: a voided record's, or a credit the
    void took the basis of (``unprimed``)."""

    task_id: int
    animal_id: int
    component: str
    health_event_id: int
    declared: date
    unprimed: bool = False


@dataclass(frozen=True)
class _PrimedCredit:
    """A PENDING round's pre-credit of a live dose that a voided record may
    have primed, with the days the round credits it by."""

    task_id: int
    animal_id: int
    component: str
    health_event_id: int
    declared: date
    days: tuple[date, ...]


async def void_health_events(
    db: AsyncSession,
    farm: Farm,
    user: User,
    events: Sequence[HealthEvent],
    animals: dict[int, Animal],
    *,
    reason: str,
    ask_again: bool,
    business_day: date,
) -> HealthVoidOutcome:
    """Void ``events`` (live, locked, one entry) and settle what they evidenced.

    ``animals`` holds the records' animals, locked by the caller.
    """
    voided_at = utcnow()
    event_ids = sorted(event.id for event in events)
    templates = list(
        (await db.execute(select(VaccineTemplate).order_by(VaccineTemplate.id))).scalars()
    )
    # Read before the void: the coverage the records gave, with the day
    # each round took the animal in, and the live credits they may have
    # primed. Column reads, not entities: the rows are deleted below.
    lost = [
        _LostCoverage(
            int(task_id),
            int(animal_id),
            str(component),
            int(event_id),
            business_date(added_at, farm.timezone),
        )
        for task_id, animal_id, component, event_id, added_at in (
            await db.execute(
                select(
                    HealthRoundCoverage.task_id,
                    HealthRoundCoverage.animal_id,
                    HealthRoundCoverage.component,
                    HealthRoundCoverage.health_event_id,
                    HealthRoundTarget.added_at,
                )
                .join(
                    HealthRoundTarget,
                    and_(
                        HealthRoundTarget.task_id == HealthRoundCoverage.task_id,
                        HealthRoundTarget.animal_id == HealthRoundCoverage.animal_id,
                    ),
                )
                .where(
                    HealthRoundCoverage.farm_id == farm.id,
                    HealthRoundCoverage.health_event_id.in_(event_ids),
                )
                .order_by(HealthRoundCoverage.task_id, HealthRoundCoverage.animal_id)
            )
        ).all()
    ]
    primed = await _primed_credits(db, farm, events, templates)
    gives_et = [event for event in events if _gives_et(event, templates)]
    et_animal_ids = sorted({event.animal_id for event in gives_et if event.animal_id is not None})
    pre_kidding_ids = (
        await pending_pre_kidding_task_ids(db, farm.id, et_animal_ids) if et_animal_ids else []
    )
    vet_check_ids = await _pending_vet_check_ids(db, farm.id, et_animal_ids)
    # kidding-litter-and-colostrum: the kidding vaccine duties (a kid's 7-day
    # ET and its quarantine booster) of the animals a voided record evidenced
    # ET for, by the evidence rule (an "ET + TT" vial under Tetanus too).
    et_evidence_ids = sorted(
        {
            event.animal_id
            for event in events
            if event.animal_id is not None and ET_TEMPLATE in record_programmes(event, templates)
        }
    )
    kidding_dose_ids = (
        await pending_kidding_dose_task_ids(db, farm.id, et_evidence_ids) if et_evidence_ids else []
    )
    # medicine-fu-01: the entries' tick checks, locked after the records, and
    # their pending duties and the entries' prescription reviews, locked with
    # the void's other duties in the one ascending pass below.
    entry_ids = sorted({event.entry_id for event in events if event.entry_id is not None})
    tick_plan = await plan_entry_tick_checks(db, farm.id, entry_ids)
    review_ids = await _pending_prescription_reviews(db, farm.id, entry_ids)
    tick_drug_before = await farm_tick_drug_for(db, farm.id) if tick_plan.checks else None
    lock_ids = sorted(
        {row.task_id for row in lost}
        | {row.task_id for row in primed}
        | set(pre_kidding_ids)
        | set(vet_check_ids)
        | set(kidding_dose_ids)
        | set(tick_plan.duty_ids)
        | set(review_ids)
    )
    locked: dict[int, Task] = (
        {
            task.id: task
            for task in (
                await db.execute(
                    select(Task)
                    .where(Task.farm_id == farm.id, Task.id.in_(lock_ids))
                    .order_by(Task.id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalars()
        }
        if lock_ids
        else {}
    )
    rounds = [
        locked[task_id]
        for task_id in sorted({row.task_id for row in lost} | {row.task_id for row in primed})
        if task_id in locked
    ]
    # Which of those credits the round's rule admits while the voided
    # records still count (under the TASK locks: a round's status is final).
    primed_before = await _still_credited(db, rounds, primed)

    # The ledger row last. Every record of one void shares its entry.
    entry_id = events[0].entry_id
    ledger: Transaction | None = None
    entry_rows: list[tuple[int, Decimal | None, int | None]] = []
    if entry_id is not None:
        active_ledger = (
            select(Transaction)
            .where(
                Transaction.farm_id == farm.id,
                Transaction.source_type == "HEALTH_EVENT",
                Transaction.source_id == entry_id,
                Transaction.voided_at.is_(None),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        # A concurrent void of another record of this entry may have voided
        # the row this statement waited on and booked its replacement, which
        # the waiting statement's snapshot cannot see: read again (a fresh
        # statement sees it) before concluding the entry has no expense.
        for _attempt in range(3):
            ledger = (await db.execute(active_ledger)).scalar_one_or_none()
            if ledger is not None:
                break
        # Read after the ledger lock: another void of this entry has
        # committed by now (it holds the same row until it does).
        entry_rows = [
            (int(row.id), row.cost, row.animal_id)
            for row in (
                await db.execute(
                    select(HealthEvent.id, HealthEvent.cost, HealthEvent.animal_id)
                    .where(
                        HealthEvent.farm_id == farm.id,
                        HealthEvent.entry_id == entry_id,
                        live_health_event(),
                    )
                    .order_by(HealthEvent.id)
                )
            ).all()
        ]

    for event in events:
        event.voided_at = voided_at
        event.voided_by_id = user.id
        event.void_reason = reason
        event.void_asks_again = ask_again
    await db.flush()
    if lost:
        await db.execute(
            delete(HealthRoundCoverage)
            .where(
                HealthRoundCoverage.farm_id == farm.id,
                HealthRoundCoverage.health_event_id.in_(event_ids),
            )
            .execution_options(synchronize_session=False)
        )
    # A credit the void took the basis of: it qualified with the voided
    # record and does not without it (the database admits removing exactly
    # such a row, health_round_fact_immutable).
    primed_after = await _still_credited(db, rounds, primed) if primed_before else set()
    unprimed = [row for row in primed if row in primed_before and row not in primed_after]
    if unprimed:
        await db.execute(
            delete(HealthRoundCoverage)
            .where(
                HealthRoundCoverage.farm_id == farm.id,
                tuple_(
                    HealthRoundCoverage.task_id,
                    HealthRoundCoverage.animal_id,
                    HealthRoundCoverage.component,
                    HealthRoundCoverage.health_event_id,
                ).in_(
                    [
                        (row.task_id, row.animal_id, row.component, row.health_event_id)
                        for row in unprimed
                    ]
                ),
            )
            .execution_options(synchronize_session=False)
        )
        lost = [
            *lost,
            *(
                _LostCoverage(
                    row.task_id,
                    row.animal_id,
                    row.component,
                    row.health_event_id,
                    row.declared,
                    unprimed=True,
                )
                for row in unprimed
            ),
        ]
    if lost:
        await _recredit_open_rounds(db, farm, rounds, lost, credited_at=voided_at)
        await _recover_from_same_day_twins(db, farm, rounds, lost, events, templates, voided_at)
        await _excuse_departed_animals(
            db, farm, user, rounds, lost, animals, business_day=business_day
        )

    outcome = HealthVoidOutcome(voided=list(events))
    if tick_plan.checks:
        outcome.tick_checks_voided, outcome.tick_duties_closed = await void_entry_tick_checks(
            db, farm, user, tick_plan, event_ids, locked, business_day
        )
        outcome.tick_drug_before = tick_drug_before
        outcome.tick_drug_after = await farm_tick_drug_for(db, farm.id)
    if review_ids:
        outcome.prescription_reviews_closed = await _close_moot_prescription_reviews(
            db,
            farm,
            user,
            [locked[task_id] for task_id in review_ids if task_id in locked],
            business_day,
        )
    if gives_et:
        # health-fu-03 hand-off: the does' pre-kidding ET + TT duties no
        # longer name the voided dose, and a vet check about two close ET
        # doses one of which no longer stands is closed.
        await refresh_pre_kidding_et_clauses(
            db,
            [locked[task_id] for task_id in pre_kidding_ids if task_id in locked],
            on=business_day,
        )
        outcome.vet_checks_closed = await _close_moot_vet_checks(
            db,
            farm,
            user,
            [locked[task_id] for task_id in vet_check_ids if task_id in locked],
            animals,
            business_day,
        )

    outcome.quarantine_asks = await _settle_the_shed(
        db, farm, user, events, animals, business_day=business_day
    )
    await decide_void_doses(
        db,
        farm,
        events,
        animals,
        lost,
        locked,
        templates,
        ask_again=ask_again,
        business_day=business_day,
        outcome=outcome,
    )
    # kidding-litter-and-colostrum (register Q6): a kid's quarantine booster
    # duty never names a voided first dose. It is skipped, and follows a live
    # copy of that dose when one stands, whatever ask_again says.
    for orphan in await orphaned_kid_early_et_boosters(
        db,
        farm.id,
        [locked[task_id] for task_id in kidding_dose_ids if task_id in locked],
        on=business_day,
    ):
        await skip_task(
            db,
            orphan.task,
            user,
            KID_EARLY_ET_BOOSTER_VOIDED_REASON,
            reference_date=business_day,
        )
        kid = animals.get(orphan.task.animal_id) if orphan.task.animal_id is not None else None
        if orphan.survivor is not None and kid is not None:
            dose_on, booster_on = orphan.survivor
            await schedule_kid_early_et_booster(
                db,
                farm.id,
                kid,
                dose_date=dose_on,
                booster_on=booster_on,
                breeding_record_id=orphan.task.breeding_record_id,
                on=business_day,
            )
    outcome.restriction_kept_animal_ids = sorted(
        {
            event.animal_id
            for event in events
            if event.suspected_scheduled_disease
            and event.animal_id is not None
            and event.animal_id in animals
            and (
                animals[event.animal_id].movement_restricted
                or animals[event.animal_id].suspected_scheduled_disease
            )
        }
    )

    voided_now = set(event_ids)
    live_after = [row for row in entry_rows if row[0] not in voided_now]
    if entry_id is not None:
        outcome.entry_live_count = len(live_after)
    if ledger is not None:
        booked = sum((row[1] for row in entry_rows if row[1] is not None), Decimal("0.00"))
        # Only an entry whose live records add up to its ledger row is
        # provably that row's whole submission (see the migration's backfill).
        if entry_rows and booked == ledger.amount:
            ledger.voided_at = voided_at
            ledger.voided_by_id = user.id
            ledger.void_reason = LEDGER_VOID_REASON.format(reason=reason)[:_MAX_VOID_REASON]
            # The active-source unique index admits the replacement only once
            # the original is voided.
            await db.flush()
            carrying = [row[1] for row in live_after if row[1] is not None]
            if carrying:
                first = events[0]
                db.add(
                    Transaction(
                        farm_id=farm.id,
                        date=ledger.date,
                        type=ledger.type,
                        category=ledger.category,
                        amount=money(sum(carrying, Decimal("0.00"))),
                        # One record left: its animal carries the cost, as
                        # a single-animal entry books it.
                        related_animal_id=live_after[0][2] if len(live_after) == 1 else None,
                        notes=_health_transaction_note(
                            first.type,
                            first.product_name or "",
                            first.disease_target or "",
                            len(live_after),
                        ),
                        created_by_id=user.id,
                        source_type=ledger.source_type,
                        source_id=ledger.source_id,
                        correction_of_id=ledger.id,
                    )
                )
                await db.flush()
            outcome.ledger_adjusted = True
    return outcome


async def _settle_the_shed(
    db: AsyncSession,
    farm: Farm,
    user: User,
    events: Sequence[HealthEvent],
    animals: dict[int, Animal],
    *,
    business_day: date,
) -> list[QuarantineAsk]:
    """What the void leaves the quarantine to do (IR26): the duties that ask
    for these goats now and did not before it. The voided records keep the
    ``ask_again`` tick: unticked, it answers what their doses had answered
    (services/quarantine_wants), never a scheduled step of the protocol. A
    vaccine's void is asked again by its catch-up round (decide_void_doses);
    a drench or a treatment only here."""
    from .quarantine_settle import asked_goats, settle_for

    if not any(
        event.type in (HealthEventType.DEWORMING.value, HealthEventType.TREATMENT.value)
        for event in events
    ):
        return []
    before = await asked_goats(db, farm.id, animals)
    await settle_for(db, farm, sorted(animals), day=business_day, actor_id=user.id)
    asks = []
    for task_id, (task, goats) in (await asked_goats(db, farm.id, animals)).items():
        new = goats - (before[task_id][1] if task_id in before else frozenset())
        if new:
            asks.append(QuarantineAsk(task, tuple(sorted(new))))
    return asks


async def _pending_prescription_reviews(
    db: AsyncSession, farm_id: int, entry_ids: Sequence[int]
) -> list[int]:
    """The PENDING prescription review duties of these entries (medicine-fu-01)."""
    if not entry_ids:
        return []
    wanted = set(entry_ids)
    rows = (
        await db.execute(
            select(Task.id, Task.title_args).where(
                Task.farm_id == farm_id,
                Task.title_key == PRESCRIPTION_REVIEW_KEY,
                Task.status == TaskStatus.PENDING.value,
            )
        )
    ).all()
    return sorted(
        int(task_id)
        for task_id, args in rows
        if isinstance(args, dict) and args.get("entry_id") in wanted
    )


async def _close_moot_prescription_reviews(
    db: AsyncSession, farm: Farm, user: User, reviews: Sequence[Task], business_day: date
) -> list[int]:
    """Skip each locked PENDING review whose entry has no live record left
    without its prescription (MISSING)."""
    closed: list[int] = []
    for review in reviews:
        if review.status != TaskStatus.PENDING.value:
            continue
        entry_id = review.title_args.get("entry_id")
        still_missing = (
            await db.execute(
                select(func.count())
                .select_from(HealthEvent)
                .where(
                    HealthEvent.farm_id == farm.id,
                    HealthEvent.entry_id == entry_id,
                    HealthEvent.prescription_state == "MISSING",
                    live_health_event(),
                )
            )
        ).scalar_one()
        if still_missing:
            continue
        await skip_task(
            db, review, user, PRESCRIPTION_REVIEW_VOIDED_REASON, reference_date=business_day
        )
        closed.append(review.id)
    return closed


def _gives_et(event: HealthEvent, templates: Sequence[VaccineTemplate]) -> bool:
    """A VACCINE record that gave ET (health-fu-03's dose_gives_et)."""
    if event.type != HealthEventType.VACCINE.value or event.animal_id is None:
        return False
    linked = next(
        (template.name for template in templates if template.id == event.schedule_template_id),
        None,
    )
    return dose_gives_et(
        template_name=linked,
        schedule_template_name=event.schedule_template_name,
        product_name=event.product_name,
        disease_target=event.disease_target,
    )


async def _pending_vet_check_ids(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int]
) -> list[int]:
    """The PENDING ET vet checks (breeding.add_et_repeat_vet_check) of these
    animals, in ascending id."""
    if not animal_ids:
        return []
    return list(
        (
            await db.execute(
                select(Task.id)
                .where(
                    Task.farm_id == farm_id,
                    Task.animal_id.in_(sorted(set(animal_ids))),
                    Task.status == TaskStatus.PENDING.value,
                    Task.category == TaskCategory.HEALTH_CHECK.value,
                    Task.title_key == ET_REPEAT_VET_CHECK_TITLE_KEY,
                )
                .order_by(Task.id)
            )
        ).scalars()
    )


async def _close_moot_vet_checks(
    db: AsyncSession,
    farm: Farm,
    user: User,
    tasks: Sequence[Task],
    animals: dict[int, Animal],
    business_day: date,
) -> list[ClosedDuty]:
    """Skip each PENDING ET vet check that names a dose date (dose_date or
    other_date) on which its animal has no live ET-giving VACCINE dose left:
    one of the two doses it asks the vet about was voided (hfu-09)."""
    closed: list[ClosedDuty] = []
    for task in tasks:
        if task.status != TaskStatus.PENDING.value or task.animal_id is None:
            continue
        args = task.title_args or {}
        named: list[date] = []
        for key in ("dose_date", "other_date"):
            value = args.get(key)
            if isinstance(value, str):
                try:
                    named.append(date.fromisoformat(value))
                except ValueError:
                    continue
        if not named:
            continue
        standing = await et_dose_dates(
            db,
            farm_id=farm.id,
            animal_ids=[task.animal_id],
            start=min(named),
            end=max(named),
        )
        live_days = set(standing.get(task.animal_id, []))
        if all(day in live_days for day in named):
            continue
        await skip_task(db, task, user, ET_VET_CHECK_VOIDED_REASON, reference_date=business_day)
        animal = animals.get(task.animal_id)
        closed.append(
            ClosedDuty(
                task_id=task.id,
                animal_id=task.animal_id,
                animal_tag=animal.tag_number if animal is not None else str(args.get("tag", "")),
            )
        )
    return closed


async def _primed_credits(
    db: AsyncSession,
    farm: Farm,
    events: Sequence[HealthEvent],
    templates: Sequence[VaccineTemplate],
) -> list[_PrimedCredit]:
    """The PENDING rounds' credits of a live dose that one of ``events`` (about
    to be voided) may have primed.

    A booster programme's credit can lean on any earlier dose: the herd rule
    (precredit_recent_coverage), the course's booster rule
    (precredit_course_coverage) and a void catch-up's schedule standing admit
    a dose that follows an earlier dose of the programme as a completed
    primary course, whatever its booster date. Since hfu-08 the herd rule
    also reads the latest dose with the doses less than
    ``BOOSTER_COUNT_MIN_DAYS`` before it as one dose (its first date and any
    vet-set date on it), so any programme's credit can lean on such a
    near-duplicate. So: coverage of the records' animals, for a programme a
    voided record evidences (record_programme_names, any linkage), citing a
    live record dated on or after that voided record (for a programme with
    no booster, less than 14 days after it) and before the day the animal
    joined the round (a dose given after that is the round's own dose, never
    re-checked). It is re-checked as of the day the animal joined and as of
    the later of the dose's date and the round's due date, the days the
    round credits by.
    """
    boosters = {template.name for template in templates if template.booster_weeks}
    evidenced: dict[tuple[int, str], date] = {}
    for event in events:
        if event.animal_id is None or event.type not in _DOSE_TYPES:
            continue
        for name in record_programmes(event, templates):
            key = (event.animal_id, name)
            evidenced[key] = min(evidenced.get(key, event.date), event.date)
    if not evidenced:
        return []
    cited = aliased(HealthEvent, name="cited")
    rows = await db.execute(
        select(
            HealthRoundCoverage.task_id,
            HealthRoundCoverage.animal_id,
            HealthRoundCoverage.component,
            HealthRoundCoverage.health_event_id,
            cited.date,
            HealthRoundTarget.added_at,
            Task.due_date,
        )
        .join(
            cited,
            and_(
                cited.id == HealthRoundCoverage.health_event_id,
                cited.farm_id == HealthRoundCoverage.farm_id,
            ),
        )
        .join(
            HealthRoundTarget,
            and_(
                HealthRoundTarget.task_id == HealthRoundCoverage.task_id,
                HealthRoundTarget.animal_id == HealthRoundCoverage.animal_id,
            ),
        )
        .join(
            Task,
            and_(
                Task.id == HealthRoundCoverage.task_id, Task.farm_id == HealthRoundCoverage.farm_id
            ),
        )
        .where(
            HealthRoundCoverage.farm_id == farm.id,
            HealthRoundCoverage.animal_id.in_(sorted({key[0] for key in evidenced})),
            HealthRoundCoverage.component.in_(sorted({key[1] for key in evidenced})),
            HealthRoundCoverage.health_event_id.not_in(sorted(event.id for event in events)),
            live_health_event(cited),
            Task.status == TaskStatus.PENDING.value,
        )
        .order_by(HealthRoundCoverage.task_id, HealthRoundCoverage.animal_id)
    )
    primed: list[_PrimedCredit] = []
    for task_id, animal_id, component, event_id, dose_day, added_at, due in rows.all():
        voided_on = evidenced.get((int(animal_id), str(component)))
        if voided_on is None or voided_on > dose_day:
            continue  # no voided record of it dated on or before the credit
        if str(component) not in boosters and (dose_day - voided_on).days >= BOOSTER_COUNT_MIN_DAYS:
            continue  # not the cited dose's near-duplicate: it never primed it
        joined = business_date(added_at, farm.timezone)
        if dose_day >= joined:
            continue  # the round's own dose
        primed.append(
            _PrimedCredit(
                int(task_id),
                int(animal_id),
                str(component),
                int(event_id),
                joined,
                tuple(sorted({joined, max(dose_day, due)})),
            )
        )
    return primed


async def _still_credited(
    db: AsyncSession, rounds: Sequence[Task], primed: Sequence[_PrimedCredit]
) -> set[_PrimedCredit]:
    """The credits in ``primed`` the round's own rule admits on any of their
    days (credited_dose_ids), among the PENDING herd rounds in ``rounds``.

    The cited record is judged as a dose of the credited component whatever
    its linkage (``counted_as_dose``), as the coverage row says it is: a
    credit the twin pass moved to an unlinked same-day copy
    (_recover_from_same_day_twins) is re-checked by the same rule that
    admitted it, so voiding the linked copy that primed it leaves a lone
    dose past its booster date asked again."""
    by_task: dict[int, list[_PrimedCredit]] = defaultdict(list)
    for row in primed:
        by_task[row.task_id].append(row)
    admitted: set[_PrimedCredit] = set()
    for task in rounds:
        rows = by_task.get(task.id)
        if not rows or task.status != TaskStatus.PENDING.value or not is_herd_round(task):
            continue
        round_ = await db.get(HealthRound, task.id)
        if round_ is None:
            continue
        cohort = await round_cohort_for_task(db, task)
        if not cohort.components:
            continue
        asked: dict[tuple[str, date], list[_PrimedCredit]] = defaultdict(list)
        for row in rows:
            for day in row.days:
                asked[(row.component, day)].append(row)
        for (component, day), candidates in sorted(asked.items()):
            cited = [row.health_event_id for row in candidates]
            ids = await credited_dose_ids(
                db,
                cohort,
                round_,
                task.category,
                component,
                day,
                cited,
                counted_as_dose=cited,
            )
            admitted.update(row for row in candidates if row.health_event_id in ids)
    return admitted


async def _recredit_open_rounds(
    db: AsyncSession,
    farm: Farm,
    rounds: Sequence[Task],
    lost: Sequence[_LostCoverage],
    *,
    credited_at: datetime,
) -> None:
    """A PENDING round re-credits the animals that lost coverage, by its own rule.

    First credit_open_rounds' rule for the animals' live doses since the
    snapshot (each as of the later of its date and the round's due date, so
    a dose given while the round was open is its own dose, whatever date the
    vet set on it: hfu-08 verification round 2), then the snapshot's
    pre-credit as of the day each animal was declared (a snapshot member's
    snapshot day, an addition's day). The rule reads the doses it always
    reads (linked doses for a whole-herd or course round, every linkage for
    a void catch-up).
    """
    for task in rounds:
        if task.status != TaskStatus.PENDING.value or not is_herd_round(task):
            continue  # a closed round stays closed, as history
        round_ = await db.get(HealthRound, task.id)
        if round_ is None:
            continue
        cohort = await round_cohort_for_task(db, task)
        if not cohort.components:
            continue
        animal_ids = sorted({row.animal_id for row in lost if row.task_id == task.id})
        if not animal_ids:
            continue
        snapshot_day = business_date(round_.snapshot_at, farm.timezone)
        dose_days = sorted(
            set(
                (
                    await db.execute(
                        select(HealthEvent.date)
                        .where(
                            HealthEvent.farm_id == farm.id,
                            HealthEvent.animal_id.in_(animal_ids),
                            HealthEvent.type == task.category,
                            HealthEvent.date >= snapshot_day,
                            live_health_event(),
                        )
                        .distinct()
                    )
                ).scalars()
            )
        )
        for dose_day in dose_days:
            await precredit_round_coverage(
                db,
                cohort,
                round_,
                task.category,
                max(dose_day, task.due_date),
                credited_at=credited_at,
                animal_ids=animal_ids,
            )
        declared: dict[date, list[int]] = defaultdict(list)
        for animal_id, added_at in (
            await db.execute(
                select(HealthRoundTarget.animal_id, HealthRoundTarget.added_at).where(
                    HealthRoundTarget.task_id == task.id,
                    HealthRoundTarget.animal_id.in_(animal_ids),
                )
            )
        ).all():
            declared[business_date(added_at, farm.timezone)].append(int(animal_id))
        for declared_day, ids in sorted(declared.items()):
            await precredit_round_coverage(
                db,
                cohort,
                round_,
                task.category,
                declared_day,
                credited_at=credited_at,
                animal_ids=sorted(ids),
            )


def _fold(value: str | None) -> str:
    return (value or "").strip().lower()


def _folded(column: InstrumentedAttribute[str | None]) -> ColumnElement[str]:
    """``_fold`` in SQL: trimmed and lower-cased."""
    return func.lower(func.btrim(func.coalesce(column, "")))


async def _recover_from_same_day_twins(
    db: AsyncSession,
    farm: Farm,
    rounds: Sequence[Task],
    lost: Sequence[_LostCoverage],
    events: Sequence[HealthEvent],
    templates: Sequence[VaccineTemplate],
    credited_at: datetime,
) -> None:
    """A PENDING round still missing a dose that a voided record gave it is
    covered by that record's live same-day twin (a duplicate entry): the
    animal's newest live VACCINE/DEWORMING record of the same type and date
    that record_programme_names counts for the component (critique #2, I13).

    * The round's own dose (the voided record is dated on or after the day
      the round took the animal in, given while it asked): the twin covers
      it whatever its linkage.
    * A pre-credit (a dose from before she joined): the round's own rule
      re-derived it from her linked doses first (_recredit_open_rounds), so
      a twin linked to the component's programme was judged there. A twin
      typed another way (an unlinked 'PPR + Goat Pox', a TT-linked 'ET +
      TT') covers it only when that same rule, counting the twin as a dose
      of the component, admits it on a day the round credits by
      (_admitted_precredit_twin). A pen entered twice whose voided copy
      leaves a lone dose past its booster date stays asked (round 1, H0),
      whatever the remaining copy's linkage; a duplicate the rule still
      admits keeps her covered, as a closed round's herd rule and her
      schedule do. A void catch-up's own rule reads every linkage already.

    Credits the void unprimed, excluded targets and targets already covered
    again are left alone."""
    by_id = {event.id: event for event in events}
    by_name = {template.name: template for template in templates}
    open_rounds = {
        task.id: task
        for task in rounds
        if task.status == TaskStatus.PENDING.value and is_herd_round(task)
    }
    for row in lost:
        if row.unprimed or row.task_id not in open_rounds:
            continue
        voided = by_id.get(row.health_event_id)
        if voided is None:
            continue
        task = open_rounds[row.task_id]
        if voided.type != task.category:
            continue
        own_dose = voided.date >= row.declared
        if not own_dose and is_void_catch_up_round(task):
            continue
        taken = (
            await db.execute(
                select(HealthRoundCoverage.component).where(
                    HealthRoundCoverage.task_id == row.task_id,
                    HealthRoundCoverage.animal_id == row.animal_id,
                    HealthRoundCoverage.component == row.component,
                )
            )
        ).first()
        excluded = await db.get(HealthRoundExclusion, (row.task_id, row.animal_id))
        if taken is not None or excluded is not None:
            continue
        twins = [
            candidate
            for candidate in (
                await db.execute(
                    select(HealthEvent)
                    .where(
                        HealthEvent.farm_id == farm.id,
                        HealthEvent.animal_id == row.animal_id,
                        HealthEvent.type == voided.type,
                        HealthEvent.date == voided.date,
                        live_health_event(),
                    )
                    .order_by(HealthEvent.id.desc())
                )
            ).scalars()
            if row.component in record_programmes(candidate, templates)
        ]
        if own_dose:
            twin = twins[0] if twins else None
        else:
            twin = await _admitted_precredit_twin(
                db, farm, task, row, twins, by_name.get(row.component)
            )
        if twin is None:
            continue
        await db.execute(
            insert(HealthRoundCoverage).values(
                task_id=row.task_id,
                animal_id=row.animal_id,
                component=row.component,
                farm_id=farm.id,
                health_event_id=twin.id,
                recorded_at=credited_at,
            )
        )


async def _admitted_precredit_twin(
    db: AsyncSession,
    farm: Farm,
    task: Task,
    row: _LostCoverage,
    twins: Sequence[HealthEvent],
    template: VaccineTemplate | None,
) -> HealthEvent | None:
    """The newest of ``twins`` (live same-day twins of a voided record an open
    whole-herd, quarantine catch-up or course round pre-credited) not linked
    to the component's programme that the round's own rule admits as the
    component's dose, counted as one (credited_dose_ids' ``counted_as_dose``),
    on a day the round credits such a dose by: the day it took the animal in
    and, for a dose given since the snapshot, the later of its date and the
    round's due date (_recredit_open_rounds' days)."""
    if template is None:
        return None
    typed_otherwise = [twin for twin in twins if twin.schedule_template_id != template.id]
    if not typed_otherwise:
        return None
    round_ = await db.get(HealthRound, task.id)
    if round_ is None:
        return None
    cohort = await round_cohort_for_task(db, task)
    if not cohort.components:
        return None
    snapshot_day = business_date(round_.snapshot_at, farm.timezone)
    for twin in typed_otherwise:
        days = {row.declared}
        if twin.date >= snapshot_day:
            days.add(max(twin.date, task.due_date))
        for day in sorted(days):
            admitted = await credited_dose_ids(
                db,
                cohort,
                round_,
                task.category,
                row.component,
                day,
                [twin.id],
                counted_as_dose=[twin.id],
            )
            if twin.id in admitted:
                return twin
    return None


async def _excuse_departed_animals(
    db: AsyncSession,
    farm: Farm,
    user: User,
    rounds: Sequence[Task],
    lost: Sequence[_LostCoverage],
    animals: dict[int, Animal],
    *,
    business_day: date,
) -> None:
    """An open round never asks a departed animal again (hfu-07's rule).

    A sold, dead or culled animal that kept its place on an open round as a
    dosed member (leave_open_rounds) and lost a dose to this void, with no
    live dose to re-credit it, is excluded there with the departure reason,
    attributed to the voiding user.
    """
    for task in rounds:
        if task.status != TaskStatus.PENDING.value or not is_herd_round(task):
            continue
        round_ = await db.get(HealthRound, task.id)
        if round_ is None:
            continue
        departed = sorted(
            {
                row.animal_id
                for row in lost
                if row.task_id == task.id
                and row.animal_id in animals
                and animals[row.animal_id].status != AnimalStatus.ACTIVE.value
            }
        )
        for animal_id in departed:
            if await db.get(HealthRoundExclusion, (task.id, animal_id)) is not None:
                continue
            # Covered or deferred on every component (herd-round-deferrals-
            # and-spacing): nothing is asked, so no exclusion.
            if (await settled_components(db, task.id, animal_id)).issuperset(
                round_.required_components
            ):
                continue
            animal = animals[animal_id]
            db.add(
                HealthRoundExclusion(
                    farm_id=farm.id,
                    task_id=task.id,
                    animal_id=animal_id,
                    reason=LEFT_THE_HERD_REASON.format(
                        status=animal.status.lower(),
                        date=(animal.status_date or business_day).isoformat(),
                    ),
                    recorded_by_id=user.id,
                    exclusion_kind=ExclusionKind.LEFT_THE_HERD.value,
                )
            )
    await db.flush()


@dataclass
class _Pair:
    """One (animal, programme or label) a voided record evidenced."""

    is_label: bool
    kinds: set[str] = field(default_factory=set)
    voided: list[HealthEvent] = field(default_factory=list)


def _herd_window_round(task: Task, component: str) -> bool:
    """A round whose rule is the herd window for ``component``: a whole-herd
    round, a quarantine catch-up, or a void catch-up asking it by the herd
    rule. Never an owed-dose round (herd-round-deferrals-and-spacing): its
    own rule is the owed dose's."""
    if not is_herd_round(task) or is_young_stock_round(task) or is_owed_session_round(task):
        return False
    if is_void_catch_up_round(task):
        listed = void_catch_up_of(task.title_args)
        return listed is not None and component in listed.herd_components
    return True


async def decide_void_doses(
    db: AsyncSession,
    farm: Farm,
    events: Sequence[HealthEvent],
    animals: dict[int, Animal],
    lost: Sequence[_LostCoverage],
    locked: dict[int, Task],
    templates: Sequence[VaccineTemplate],
    *,
    ask_again: bool,
    business_day: date,
    outcome: HealthVoidOutcome,
) -> None:
    """Settle every (animal, programme or label) the voided records evidenced.

    Evidence: record_programme_names, the components of the coverage the void
    removed (with the credits it unprimed), the label of a record on no
    programme, and each '+' part of a VACCINE target that names none. For an
    ACTIVE animal, exactly one outcome, in this order:

    0. a label or a programme that never repeats (the pre-kidding course, the
       anti-coccidial drench, deworming since health-07): a live same-day twin
       covers it, or (a programme) an open round or a pending protocol duty of
       her batch asks it, as step 2 reads them (a deworming round the voided
       dose answered asks her again): nothing; otherwise NOT_ASKED_AGAIN;
    1. the rule: the herd rule anchored on the day the latest closed herd
       round that lost it took her in, when a closed herd round lost it and
       no open round did; otherwise her schedule;
    2. an open round or a pending protocol duty of her batch asks it: nothing;
    3. her schedule shows its first dose not due yet and she has none: AGE;
    4. she does not owe it by the rule (catch_up_pair_standing): nothing;
    5. the round that lost it, or an open round declaring it, excluded her:
       EXCLUDED;
    6. she is in batch quarantine and her protocol never gives it: QUARANTINE;
    7. deworming, or a deworming record: NOT_ASKED_AGAIN (health-08);
    8. ask_again unticked: ASK_AGAIN_OFF;
    9. a catch-up round, one per distinct set of (programme, rule, anchor),
       at most MAX_BATCH_COUNT animals each (OVER_LIMIT past it).

    kidding-litter-and-colostrum (register Q6): for ET, after step 2, an
    ACTIVE kid whose kidding stored no colostral ET protection and whose ET
    valid window opens after the business day (early_et_void_standing) is
    asked by its PENDING 7-day ET duty (nothing), or, with no live ET dose,
    owed its early ET now, never AGE: with ``ask_again`` its kid_early_et
    duty is issued again (reissue_kid_early_et_duty), unticked it is
    ASK_AGAIN_OFF. Every other pair keeps the ladder above.
    """
    by_name = {template.name: template for template in templates}
    pairs: dict[tuple[int, str], _Pair] = {}

    def evidence(animal_id: int, name: str, *, label: bool, kind: str) -> _Pair:
        pair = pairs.setdefault((animal_id, name), _Pair(is_label=label))
        pair.kinds.add(kind)
        return pair

    for event in events:
        if event.animal_id is None or event.type not in _DOSE_TYPES:
            continue
        animal = animals.get(event.animal_id)
        if animal is None or animal.status != AnimalStatus.ACTIVE.value:
            continue  # it left the herd: nothing is owed
        names = set(record_programmes(event, templates))
        names.update(row.component for row in lost if row.health_event_id == event.id)
        if not names:
            label = next(
                (
                    value.strip()
                    for value in (
                        event.schedule_template_name,
                        event.disease_target,
                        event.product_name,
                    )
                    if value and value.strip()
                ),
                "Deworming" if event.type == HealthEventType.DEWORMING.value else event.type,
            )
            evidence(event.animal_id, label, label=True, kind=event.type).voided.append(event)
            continue
        for name in names:
            evidence(event.animal_id, name, label=False, kind=event.type).voided.append(event)
        target = event.disease_target or ""
        if event.type == HealthEventType.VACCINE.value and "+" in target:
            for part in (item.strip() for item in target.split("+")):
                if not _words(part) or part in by_name:
                    continue
                if record_programme_names(
                    linked=None,
                    event_type=event.type,
                    schedule_template_name=None,
                    product_name=None,
                    disease_target=part,
                    programmes=templates,
                    # Whether the target's text names a programme, nothing more.
                    seller_unverified=False,
                ):
                    continue
                evidence(event.animal_id, part, label=True, kind=event.type).voided.append(event)
    # Credits the void unprimed: their component is evidenced too (the
    # voided record primed it), for an animal still on the farm.
    for row in lost:
        if not row.unprimed:
            continue
        animal = animals.get(row.animal_id)
        task = locked.get(row.task_id)
        if animal is None or animal.status != AnimalStatus.ACTIVE.value or task is None:
            continue
        evidence(row.animal_id, row.component, label=False, kind=task.category)

    unasked: list[UnaskedDose] = []
    candidates: list[tuple[int, str, CatchUpRule, date | None]] = []

    def report(animal_id: int, name: str, reason: UnaskReason) -> None:
        unasked.append(UnaskedDose(animal_id, animals[animal_id].tag_number, name, reason))

    # Step 0 and the rule, per pair.
    to_rule: dict[tuple[int, str], tuple[CatchUpRule, date | None]] = {}
    never_repeats: dict[str, list[int]] = defaultdict(list)
    for (animal_id, name), pair in sorted(pairs.items()):
        template = by_name.get(name)
        if pair.is_label or template is None or not template.repeat_months:
            if not await _has_same_day_twin(db, farm.id, pair.voided):
                if pair.is_label or template is None:
                    report(animal_id, name, "NOT_ASKED_AGAIN")
                else:
                    never_repeats[name].append(animal_id)
            continue
        rows = [row for row in lost if row.animal_id == animal_id and row.component == name]
        pending = any(
            locked[row.task_id].status == TaskStatus.PENDING.value
            for row in rows
            if row.task_id in locked
        )
        anchors: list[date] = []
        for row in rows:
            task = locked.get(row.task_id)
            if (
                task is None
                or task.status not in (TaskStatus.DONE.value, TaskStatus.VERIFIED.value)
                or not _herd_window_round(task, name)
            ):
                continue
            stored = void_catch_up_of(task.title_args) if is_void_catch_up_round(task) else None
            anchors.append(
                (stored.anchor_of(name) or row.declared) if stored is not None else row.declared
            )
        if anchors and not pending:
            to_rule[(animal_id, name)] = ("herd", max(anchors))
        else:
            to_rule[(animal_id, name)] = ("schedule", None)

    # Step 0's programmes that never repeat: nothing asks them again unless
    # an open round or a pending protocol duty still does.
    for name, ids in sorted(never_repeats.items()):
        asked = await _asked_elsewhere(db, farm.id, name, ids, business_day)
        for animal_id in sorted(ids):
            if animal_id not in asked:
                report(animal_id, name, "NOT_ASKED_AGAIN")

    by_component: dict[str, list[int]] = defaultdict(list)
    for animal_id, name in to_rule:
        by_component[name].append(animal_id)
    decided: dict[tuple[int, str], bool] = {}
    # Colostrally unprotected kids below ET's valid window with no live ET
    # dose and no 7-day ET duty: owed their early ET now (register Q6).
    early_owed: list[int] = []
    for name, ids in sorted(by_component.items()):
        template = by_name[name]
        # 2. Who already asks.
        asked = await _asked_elsewhere(db, farm.id, name, ids, business_day)
        if name == ET_TEMPLATE:
            standing_early = await early_et_void_standing(
                db,
                farm.id,
                [animals[animal_id] for animal_id in sorted(ids) if animal_id not in asked],
                on=business_day,
            )
            asked |= standing_early.pending
            early_owed.extend(sorted(standing_early.owed))
        remaining = [
            animal_id
            for animal_id in sorted(ids)
            if animal_id not in asked and not (name == ET_TEMPLATE and animal_id in early_owed)
        ]
        if not remaining:
            continue
        # 3. Not due yet for her age, and no dose.
        evidence_now = await load_dose_evidence(
            db, farm.id, remaining, [template], upto=business_day
        )
        too_young = set()
        for animal_id in remaining:
            found = evidence_now.get(animal_id, {}).get(template.id)
            standing_row = schedule_standing(
                template, found, animals[animal_id].effective_dob, business_day
            )
            if standing_row.status == "UPCOMING" and (found is None or not found.doses):
                too_young.add(animal_id)
                report(animal_id, name, "AGE")
        # 4. Owed by the pair's rule (the function the catch-up credits by).
        groups: dict[tuple[CatchUpRule, date | None], list[int]] = defaultdict(list)
        for animal_id in remaining:
            if animal_id not in too_young:
                groups[to_rule[(animal_id, name)]].append(animal_id)
        for (rule, anchor), group_ids in sorted(
            groups.items(), key=lambda item: (item[0][0], item[0][1] or date.min)
        ):
            standing = await catch_up_pair_standing(
                db, farm.id, template, group_ids, business_day, rule=rule, anchor=anchor
            )
            for animal_id in group_ids:
                decided[(animal_id, name)] = standing[animal_id][0]

    owing = sorted(key for key, owed in decided.items() if owed)
    if owing:
        excluded_pairs = (
            {
                (int(task_id), int(animal_id))
                for task_id, animal_id in (
                    await db.execute(
                        select(HealthRoundExclusion.task_id, HealthRoundExclusion.animal_id).where(
                            HealthRoundExclusion.farm_id == farm.id,
                            HealthRoundExclusion.task_id.in_(sorted({row.task_id for row in lost})),
                            HealthRoundExclusion.animal_id.in_(sorted({key[0] for key in owing})),
                            # herd-round-deferrals-and-spacing: only an
                            # exclusion that ends the dose; an OTHER one is
                            # owed at the next session (owed_doses asks it).
                            HealthRoundExclusion.exclusion_kind.in_(sorted(ENDING_EXCLUSION_KINDS)),
                        )
                    )
                ).all()
            }
            if lost
            else set()
        )
        open_excluded: dict[str, set[int]] = {}
        quarantine: dict[str, tuple[set[int], set[int]]] = {}
        for name in sorted({key[1] for key in owing}):
            ids = sorted(animal_id for animal_id, owed_name in owing if owed_name == name)
            open_excluded[name] = set(
                (
                    await db.execute(
                        select(Animal.id).where(
                            Animal.farm_id == farm.id,
                            Animal.id.in_(ids),
                            excluded_by_open_round_clause(name),
                        )
                    )
                ).scalars()
            )
            quarantine[name] = await batch_protocol_gives_ids(db, farm.id, name, ids)
        for animal_id, name in owing:
            pair = pairs[(animal_id, name)]
            losing_excluded = any(
                (row.task_id, animal_id) in excluded_pairs
                for row in lost
                if row.animal_id == animal_id and row.component == name
            )
            in_quarantine, protocol_gives = quarantine[name]
            if losing_excluded or animal_id in open_excluded[name]:
                report(animal_id, name, "EXCLUDED")
            elif animal_id in in_quarantine and animal_id not in protocol_gives:
                report(animal_id, name, "QUARANTINE")
            elif name == "Deworming" or HealthEventType.DEWORMING.value in pair.kinds:
                report(animal_id, name, "NOT_ASKED_AGAIN")
            else:
                rule, anchor = to_rule[(animal_id, name)]
                candidates.append((animal_id, name, rule, anchor))

    outcome.unasked_without_ask_again = sorted(
        [
            *unasked,
            *(
                UnaskedDose(animal_id, animals[animal_id].tag_number, name, "ASK_AGAIN_OFF")
                for animal_id, name, _rule, _anchor in candidates
            ),
            *(
                UnaskedDose(animal_id, animals[animal_id].tag_number, ET_TEMPLATE, "ASK_AGAIN_OFF")
                for animal_id in early_owed
            ),
        ],
        key=_unasked_order,
    )
    if not ask_again:
        outcome.unasked = list(outcome.unasked_without_ask_again)
        return
    # Asked again: the kid's 7-day ET duty, before any catch-up round.
    for animal_id in early_owed:
        await reissue_kid_early_et_duty(db, farm.id, animals[animal_id], on=business_day)
    # One catch-up per distinct owed set of (programme, rule, anchor).
    owed_sets: dict[int, set[tuple[str, CatchUpRule, date | None]]] = defaultdict(set)
    for animal_id, name, rule, anchor in candidates:
        owed_sets[animal_id].add((name, rule, anchor))
    groups_by_set: dict[frozenset[tuple[str, CatchUpRule, date | None]], list[int]] = defaultdict(
        list
    )
    for animal_id, owed_set in owed_sets.items():
        groups_by_set[frozenset(owed_set)].append(animal_id)
    source_event_ids = sorted(event.id for event in events)
    for owed, group in sorted(
        groups_by_set.items(), key=lambda item: (min(item[1]), sorted(_set_key(item[0])))
    ):
        listed = sorted(group)[:MAX_BATCH_COUNT]
        for animal_id in sorted(group)[MAX_BATCH_COUNT:]:
            for name, _rule, _anchor in sorted(owed, key=_owed_key):
                report(animal_id, name, "OVER_LIMIT")
        catch_up = await _issue_catch_up_round(
            db, farm, owed, listed, source_event_ids, business_day
        )
        if catch_up is None:  # pragma: no cover - its animals are ACTIVE and owe it
            for animal_id in listed:
                for name, _rule, _anchor in sorted(owed, key=_owed_key):
                    report(animal_id, name, "NOT_ASKED_AGAIN")
            continue
        targets = set(
            (
                await db.execute(
                    select(HealthRoundTarget.animal_id).where(
                        HealthRoundTarget.task_id == catch_up.task.id
                    )
                )
            ).scalars()
        )
        for animal_id in listed:
            if animal_id not in targets:  # pragma: no cover - listed animals are ACTIVE
                for name, _rule, _anchor in sorted(owed, key=_owed_key):
                    report(animal_id, name, "NOT_ASKED_AGAIN")
        catch_up.animal_ids = [animal_id for animal_id in listed if animal_id in targets]
        outcome.catch_ups.append(catch_up)
    outcome.unasked = sorted(unasked, key=_unasked_order)


async def _asked_elsewhere(
    db: AsyncSession, farm_id: int, name: str, ids: Sequence[int], business_day: date
) -> set[int]:
    """Which of ``ids`` an open round (owed_by_another_round_clause) or a
    pending quarantine-protocol duty of their batch (owed_by_batch_protocol_ids)
    still asks for programme ``name``: the void's step 2, and step 0's for a
    programme that never repeats."""
    asked = set(
        (
            await db.execute(
                select(Animal.id).where(
                    Animal.farm_id == farm_id,
                    Animal.id.in_(sorted(ids)),
                    owed_by_another_round_clause(
                        name, exclude_task_id=None, young_stock_only=False, since=None
                    ),
                )
            )
        ).scalars()
    )
    asked |= await owed_by_batch_protocol_ids(
        db,
        farm_id,
        name,
        [animal_id for animal_id in sorted(ids) if animal_id not in asked],
        business_day,
    )
    # herd-round-deferrals-and-spacing: a dose the one deferral rule held
    # back, or a hand exclusion of kind OTHER left, is asked by the farm's
    # next owed-dose round (owed_doses), never by a void catch-up.
    remaining = [animal_id for animal_id in sorted(ids) if animal_id not in asked]
    if remaining:
        asked |= {
            animal_id
            for animal_id, programme in await owed_doses(
                db, farm_id, animal_ids=remaining, programmes=[name]
            )
        }
    return asked


def _set_key(owed: frozenset[tuple[str, CatchUpRule, date | None]]) -> list[tuple[str, str, str]]:
    return [(name, rule, anchor.isoformat() if anchor else "") for name, rule, anchor in owed]


def _owed_key(item: tuple[str, CatchUpRule, date | None]) -> tuple[str, str, str]:
    name, rule, anchor = item
    return (name, rule, anchor.isoformat() if anchor else "")


def _unasked_order(line: UnaskedDose) -> tuple[int, str, str]:
    return (line.animal_id, line.component, line.reason)


async def _has_same_day_twin(db: AsyncSession, farm_id: int, voided: Sequence[HealthEvent]) -> bool:
    """A live record stands for one of ``voided`` on its own day: same animal,
    type and date, the same product and target (trimmed, any case)."""
    for event in voided:
        twin = (
            await db.execute(
                select(HealthEvent.id)
                .where(
                    HealthEvent.farm_id == farm_id,
                    HealthEvent.animal_id == event.animal_id,
                    HealthEvent.date == event.date,
                    HealthEvent.type == event.type,
                    _folded(HealthEvent.product_name) == _fold(event.product_name),
                    _folded(HealthEvent.disease_target) == _fold(event.disease_target),
                    HealthEvent.id != event.id,
                    live_health_event(),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if twin is not None:
            return True
    return False


async def _issue_catch_up_round(
    db: AsyncSession,
    farm: Farm,
    owed: frozenset[tuple[str, CatchUpRule, date | None]],
    animal_ids: list[int],
    source_event_ids: list[int],
    business_day: date,
) -> CatchUp | None:
    """One herd-level catch-up round, due today, listing only these animals,
    each owing exactly ``owed``: its components, which of them it asks by the
    herd rule, and each such component's anchor day."""
    components = sorted({name for name, _rule, _anchor in owed})
    herd_anchors = {
        name: anchor.isoformat()
        for name, rule, anchor in owed
        if rule == "herd" and anchor is not None
    }
    herd_components = sorted(herd_anchors)
    title_args: dict[str, object] = {
        "components": components,
        "herd_components": herd_components,
        "herd_anchors": herd_anchors,
        "animal_ids": sorted(animal_ids),
        "source_event_ids": sorted(source_event_ids),
        "due_date": business_day.isoformat(),
    }
    # The English fallback within the column; the components are in the args.
    title = VOID_CATCH_UP_TITLE.format(components=", ".join(components))[:MAX_TASK_TITLE_LENGTH]
    # The cohort rule reads only the duty's server-owned identity, so an
    # unsaved row describes it exactly (as the quarantine catch-up probes).
    planned = Task(
        farm_id=farm.id,
        title=title,
        due_date=business_day,
        category=TaskCategory.VACCINE.value,
        title_key=VOID_CATCH_UP_ROUND_KEY,
        title_args=dict(title_args),
    )
    if not await round_cohort_has_members(
        db, await round_cohort_for_task(db, planned), business_day
    ):
        return None
    task = await _add_task(
        db,
        farm.id,
        title,
        business_day,
        TaskCategory.VACCINE,
        title_key=VOID_CATCH_UP_ROUND_KEY,
        title_args=title_args,
    )
    await db.flush()
    round_ = await ensure_round_snapshot(db, task, snapshot_day=business_day)
    if await round_is_complete(db, round_):  # pragma: no cover - every listed animal owes
        await complete_task(db, task, None)
    return CatchUp(
        task=task,
        components=components,
        herd_components=herd_components,
        herd_anchors=herd_anchors,
        animal_ids=sorted(animal_ids),
    )
