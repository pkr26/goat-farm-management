"""The quarantine treatment steps (quarantine-v2 round B; plan design 10,
R58, R59, R61; repair 1: D9, IR9).

A treatment step (the ward's skin-parasite treatment and its repeat, a late
joiner's second treatment, a mange treatment and repeat, a tick-fever
treatment) is closed by its Done, which is refused (409
TREATMENT_RECORD_REQUIRED, with each goat's need) until a live farm record of
the step's evidence (``TREATMENT_EVIDENCE``) covers every goat it lists, or
the goat was left out with a reason recorded on the step (``left_out``: a kid
under the drug label's minimum age; on a mange or tick-fever step, the
owner's only):

* skin steps: an acaricide or lousicide, by any route;
* mange steps: the vet's ivermectin INJECTION (R59 (2); MSD: oral ivermectin
  'is not labeled for treatment or control of mange'), its route the
  record's own, else the route of the registered product given that carries
  it (the medicine register's rule, services/medicines.record_route; a dose
  with no route at all is ROUTE_UNKNOWN: void it and record it again with
  the route, never give it twice);
* tick fever: buparvaquone, diminazene, imidocarb or oxytetracycline (DAHD
  SVTG 4.2), matched to the smear's organism when it names one (Anaplasma:
  oxytetracycline or imidocarb; Babesia: diminazene or imidocarb; Theileria:
  buparvaquone).

Only the farm's own live TREATMENT or DEWORMING records count (never a
seller's, given_before_purchase), and never an acaricide whose tick recheck
FAILED (R60, repair 5: the ticks were still there), the other sets of that same
treatment included (repair 7: ``dose_history``). The treatment it was for is
owed again from the day the ticks were found alive. A duty of the settle step
says from which day a dose counts for each goat (``title_args.counts_from``)
and from which day her next one is good (``asked_from``: 14 days after her last
dose, whatever that dose was); an older duty counts from ``treat_from`` (the
finding or sample day; never the wall-clock creation time, IR17), a repeat 14
days after the dose it repeats. The medicine register sets each record's
withdrawal; this rule only reads the records.

What each goat still needs, and when (the shed's two treatments 14 or more days
apart, the mange course, the tick-fever drug) is a want of the one settle step
(services/quarantine_wants, services/quarantine_settle): derived from her live
doses and the live findings after every record, void and correction, so a Done
books nothing itself (IR23).

A shed-wide step names the goats due on its day; one made before repair 5 lists
every ACTIVE goat in the quarantine shed. A goat-list step lists the goats it
names still there. The goats already treated on an open step are named in its
``treated_ids``: nobody is asked to treat them again (repair 7).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import String, and_, func, or_, select
from sqlalchemy.dialects.postgresql import array as postgresql_array
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from ..models import (
    Animal,
    AnimalStatus,
    AnimalTestResult,
    AnimalTestSample,
    Bucket,
    HealthEvent,
    HealthEventType,
    Task,
    TickCheck,
    live_health_event,
)
from ..models import medicine_reference as ref
from ..models.helpers import left_out_for_good, treated_already
from ..models.medicine_reference import ACARICIDES, TICK_FEVER_DRUGS
from ..models.medicines import HealthEventProduct, MedicineProduct, MedicineProductSubstance
from ..models.quarantine_results import POSITIVE, SKIN_SCRAPING, TEST_SKIN_SCRAPING
from .quarantine_steps import ward_goats
from .test_results import (
    MANGE_REPEAT_KEY,
    MANGE_TREATMENT_KEY,
    MANGE_TREATMENT_REPEAT_DAYS,
    SKIN_REPEAT_KEY,
    SKIN_REPEAT_LATE_KEY,
    SKIN_TREATMENT_KEY,
    SKIN_TREATMENT_REPEAT_DAYS,
    TICK_FEVER_TREATMENT_KEY,
    WARD_TREATMENT_KEYS,
)

TREATMENT_EVENT_TYPES: tuple[str, ...] = (
    HealthEventType.TREATMENT.value,
    HealthEventType.DEWORMING.value,
)
TICK_FEVER_EVIDENCE: tuple[str, ...] = (*TICK_FEVER_DRUGS, "oxytetracycline")
# DAHD SVTG 4.2: the drugs that treat each organism a positive smear names.
ORGANISM_DRUGS: Mapping[str, frozenset[str]] = {
    "ANAPLASMA": frozenset({"oxytetracycline", "imidocarb"}),
    "BABESIA": frozenset({"diminazene", "imidocarb"}),
    "THEILERIA": frozenset({"buparvaquone"}),
}
# The need codes a refusal names per goat.
NEED_CLASS = "CLASS"
NEED_INJECTION = "INJECTION"
NEED_ROUTE_UNKNOWN = "ROUTE_UNKNOWN"
NEED_REPEAT_GAP = "REPEAT_GAP"
NEED_ORGANISM = "ORGANISM"
# Repair 6: somebody left her out of an earlier treatment; this one asks again.
NEED_LEFT_OUT_BEFORE = "LEFT_OUT_BEFORE"
# Owner only: a goat left out of a mange or tick-fever step.
OWNER_LEAVE_OUT_KEYS: frozenset[str] = frozenset(
    {MANGE_TREATMENT_KEY, MANGE_REPEAT_KEY, TICK_FEVER_TREATMENT_KEY}
)


@dataclass(frozen=True)
class TreatmentEvidence:
    """What a treatment step's Done needs: one of ``substances``, by
    injection when ``injection``; a repeat counts a dose only
    ``repeat_days`` after the dose it repeats."""

    substances: tuple[str, ...]
    injection: bool = False
    repeat_days: int | None = None


TREATMENT_EVIDENCE: Mapping[str, TreatmentEvidence] = {
    SKIN_TREATMENT_KEY: TreatmentEvidence(ACARICIDES),
    SKIN_REPEAT_KEY: TreatmentEvidence(ACARICIDES, repeat_days=SKIN_TREATMENT_REPEAT_DAYS),
    SKIN_REPEAT_LATE_KEY: TreatmentEvidence(ACARICIDES, repeat_days=SKIN_TREATMENT_REPEAT_DAYS),
    MANGE_TREATMENT_KEY: TreatmentEvidence(("ivermectin",), injection=True),
    MANGE_REPEAT_KEY: TreatmentEvidence(
        ("ivermectin",), injection=True, repeat_days=MANGE_TREATMENT_REPEAT_DAYS
    ),
    TICK_FEVER_TREATMENT_KEY: TreatmentEvidence(TICK_FEVER_EVIDENCE),
}


@dataclass(frozen=True)
class Dose:
    """One live farm dose of the evidence's substances to one goat."""

    event_id: int
    animal_id: int
    day: date
    substances: frozenset[str]
    route_class: str | None


@dataclass(frozen=True)
class FailedDose:
    """A dose the ticks survived (R60): a live tick recheck counted them alive
    on ``found_on``. It never counts, and the treatment it was for is owed again
    from that day."""

    day: date
    check_id: int
    found_on: date
    substances: tuple[str, ...]


# Repair 5 (IR25, RR1): under 14 days after her last dose of one kind, a goat
# in the shed has another only on a person's word: a tick or mite treatment, an
# ivermectin injection, diminazene, imidocarb. (Buparvaquone again after 48
# hours and a daily oxytetracycline course are the courses themselves.)
_REPEAT_KINDS: tuple[tuple[str, tuple[str, ...], bool], ...] = (
    ("ACARICIDE", ACARICIDES, False),
    ("IVERMECTIN_INJECTION", ("ivermectin",), True),
    ("DIMINAZENE", ("diminazene",), False),
    ("IMIDOCARB", ("imidocarb",), False),
)
EARLY_REPEAT_DAYS = SKIN_TREATMENT_REPEAT_DAYS


@dataclass(frozen=True)
class EarlyRepeat:
    """A goat whose last dose of this kind (``last_on``) is under 14 days
    away; ``next_on`` is the next good day."""

    animal_id: int
    tag: str
    kind: str
    last_on: date
    next_on: date


@dataclass(frozen=True)
class Need:
    animal_id: int
    tag: str
    need: str
    earliest: date | None = None


@dataclass(frozen=True)
class Coverage:
    """Who a treatment step lists, the qualifying dose day of each covered
    goat (``covered``), and what each goat still needs (``needs``)."""

    listed: tuple[Animal, ...]
    covered: dict[int, date]
    left_out: frozenset[int]
    missing: tuple[Animal, ...]
    needs: tuple[Need, ...] = field(default_factory=tuple)

    @property
    def latest_dose(self) -> date | None:
        return max(self.covered.values()) if self.covered else None


def left_out_ids(task: Task) -> frozenset[int]:
    """The goats left out of this duty for good; one to be asked again on a
    later day (``again_on``) is asked then on a duty of her own."""
    return left_out_for_good(task.title_args or {})


def left_out_before(task: Task) -> dict[int, tuple[str, str, date | None]]:
    """{goat: (tag, reason, day)} of the goats this duty asks although somebody
    left them out of an earlier treatment (repair 6: her form starts without
    her tick, and says why)."""
    raw = (task.title_args or {}).get("left_out_before")
    return {
        int(item["animal_id"]): (
            str(item.get("tag") or ""),
            str(item.get("reason") or ""),
            _iso(item.get("on")),
        )
        for item in (raw if isinstance(raw, list) else [])
        if isinstance(item, dict) and isinstance(item.get("animal_id"), int)
    }


def _iso(value: object) -> date | None:
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def treat_from(task: Task) -> date:
    """The first day a first-round dose counts: ``title_args.treat_from``
    (the finding or sample day), else the step's due date (IR17)."""
    return _iso((task.title_args or {}).get("treat_from")) or task.due_date


async def treatment_listed(db: AsyncSession, task: Task) -> list[Animal]:
    """The goats a treatment step lists now (a shed-wide step made before
    repair 5 names none: every goat in the shed)."""
    if (task.title_key or "") in WARD_TREATMENT_KEYS and "animal_ids" not in (
        task.title_args or {}
    ):
        return await ward_goats(db, task.farm_id)
    named = {
        item for item in (task.title_args or {}).get("animal_ids", []) if isinstance(item, int)
    }
    if not named:
        return []
    return list(
        (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == task.farm_id,
                    Animal.id.in_(sorted(named)),
                    Animal.status == AnimalStatus.ACTIVE.value,
                    Animal.current_bucket == Bucket.QUARANTINE.value,
                )
                .order_by(Animal.id)
            )
        ).scalars()
    )


@dataclass(frozen=True)
class VoidedDose:
    """A dose of hers that was voided."""

    day: date
    voided_at: datetime
    substances: frozenset[str]
    batch_id: int | None
    is_drench: bool
    # False: 'ask for it again' was unticked in the void dialog, a person's
    # decision about the facts it was given for.
    asks_again: bool


async def voided_doses(
    db: AsyncSession, farm_id: int, animal_ids: Collection[int]
) -> dict[int, list[VoidedDose]]:
    """Each goat's voided doses, the first voided first (a declared history
    read): a wrong dose is owed again from the day after its void, and one
    voided without 'ask again' is not (repair 5, EC18, IR26)."""
    found: dict[int, list[VoidedDose]] = {}
    for animal_id, day, voided_at, substances, batch_id, kind, asks in (
        await db.execute(
            select(
                HealthEvent.animal_id,
                func.coalesce(HealthEvent.dosed_on, HealthEvent.date),
                HealthEvent.voided_at,
                HealthEvent.substances,
                HealthEvent.purchase_batch_id,
                HealthEvent.type,
                HealthEvent.void_asks_again,
            )
            .where(
                HealthEvent.farm_id == farm_id,
                HealthEvent.animal_id.in_(sorted(animal_ids) or [0]),
                HealthEvent.voided_at.is_not(None),
            )
            .order_by(HealthEvent.voided_at, HealthEvent.id)
        )
    ).all():
        found.setdefault(int(animal_id), []).append(
            VoidedDose(
                day,
                voided_at,
                frozenset(str(item) for item in substances or ()),
                batch_id,
                kind == HealthEventType.DEWORMING.value,
                asks is not False,
            )
        )
    return found


async def qualifying_doses(
    db: AsyncSession,
    farm_id: int,
    animal_ids: Sequence[int],
    substances: Sequence[str],
    *,
    since: date,
) -> dict[int, list[Dose]]:
    """The doses of ``dose_history`` that count."""
    counting, _failed = await dose_history(db, farm_id, animal_ids, substances, since=since)
    return counting


async def dose_history(
    db: AsyncSession,
    farm_id: int,
    animal_ids: Sequence[int],
    substances: Sequence[str],
    *,
    since: date,
) -> tuple[dict[int, list[Dose]], dict[int, list[FailedDose]]]:
    """Each goat's live farm TREATMENT or DEWORMING doses giving one of
    ``substances`` dated (dosed_on, else the record date) on or after
    ``since``, oldest first: those that count, with each dose's route class
    (the record's own, else the given registered products' that carry those
    substances), and the acaricides the ticks survived (``FailedDose``): the
    dose's own record has a FAILED recheck, or it has none of its own and
    belongs to the treatment another record's recheck stands for (the quarantine
    pen's or her batch's, of a drug of the same class, given within a day of it:
    a test dip the day before, a second set, services/tick_checks
    SAME_TREATMENT)."""
    ids = sorted(set(animal_ids))
    if not ids or not substances:
        return {}, {}
    dose_day = func.coalesce(HealthEvent.dosed_on, HealthEvent.date)
    entry = func.coalesce(HealthEvent.entry_id, HealthEvent.id)
    failed, own = aliased(TickCheck), aliased(TickCheck)
    apart = ref.TICK_CHECK_SAME_TREATMENT_DAYS
    rechecked_itself = and_(
        own.farm_id == HealthEvent.farm_id,
        own.entry_id == entry,
        own.voided_at.is_(None),
        own.answer.in_(ref.RECHECKED_TICK_ANSWERS),
    )
    survived = and_(
        failed.farm_id == HealthEvent.farm_id,
        failed.result == "FAILED",
        failed.voided_at.is_(None),
        failed.substances.has_any(postgresql_array(list(substances), type_=String)),
        or_(
            failed.entry_id == entry,
            and_(
                own.id.is_(None),
                or_(
                    failed.bucket == Bucket.QUARANTINE.value,
                    failed.purchase_batch_id == Animal.purchase_batch_id,
                ),
                (failed.treated_on - dose_day).between(-apart, apart),
            ),
        ),
    )
    rows = (
        await db.execute(
            select(
                HealthEvent.id,
                HealthEvent.animal_id,
                dose_day,
                HealthEvent.substances,
                HealthEvent.route,
                (failed.entry_id == entry).label("its_own"),
                failed.id,
                failed.counted_on,
                failed.substances,
                failed.classes,
            )
            .join(
                Animal,
                and_(Animal.farm_id == HealthEvent.farm_id, Animal.id == HealthEvent.animal_id),
            )
            .outerjoin(own, rechecked_itself)
            .outerjoin(failed, survived)
            .where(
                HealthEvent.farm_id == farm_id,
                HealthEvent.animal_id.in_(ids),
                HealthEvent.type.in_(list(TREATMENT_EVENT_TYPES)),
                HealthEvent.given_before_purchase.is_(False),
                HealthEvent.substances.has_any(postgresql_array(list(substances), type_=String)),
                dose_day >= since,
                live_health_event(),
            )
            .order_by(HealthEvent.animal_id, dose_day, HealthEvent.id, failed.counted_on, failed.id)
        )
    ).all()
    if not rows:
        return {}, {}
    wanted = set(substances)
    given_doses: dict[int, tuple[int, date, frozenset[str], str | None]] = {}
    lost: dict[int, FailedDose] = {}
    for event_id, goat, day, given, route, its_own, check_id, found_on, drugs, classes in rows:
        taken = frozenset(given or ()) & wanted
        given_doses[int(event_id)] = (int(goat), day, taken, route)
        if check_id is not None and (
            its_own or set(classes) & set(ref.acaricide_classes_of(taken))
        ):
            lost[int(event_id)] = FailedDose(day, int(check_id), found_on, ref.ordered(drugs))
    product_routes = await _product_routes(db, farm_id, sorted(given_doses), substances)
    counting: dict[int, list[Dose]] = {}
    failures: dict[int, list[FailedDose]] = {}
    for event_id, (goat, day, taken, route) in given_doses.items():
        if event_id in lost:
            failures.setdefault(goat, []).append(lost[event_id])
            continue
        route_class: str | None = ref.route_class(route) if route else None
        if route_class is None:
            kinds = product_routes.get(event_id, set()) - {None}
            route_class = next(iter(kinds)) if len(kinds) == 1 else None
        counting.setdefault(goat, []).append(Dose(event_id, goat, day, taken, route_class))
    return counting, failures


async def _product_routes(
    db: AsyncSession, farm_id: int, event_ids: Sequence[int], substances: Sequence[str]
) -> dict[int, set[str | None]]:
    """{record: the route classes of its given registered products that carry
    one of ``substances``}."""
    found: dict[int, set[str | None]] = {}
    for event_id, route in (
        await db.execute(
            select(HealthEventProduct.health_event_id, MedicineProduct.route)
            .join(
                MedicineProduct,
                (MedicineProduct.id == HealthEventProduct.product_id)
                & (MedicineProduct.farm_id == HealthEventProduct.farm_id),
            )
            .join(
                MedicineProductSubstance,
                (MedicineProductSubstance.product_id == HealthEventProduct.product_id)
                & (MedicineProductSubstance.farm_id == HealthEventProduct.farm_id),
            )
            .where(
                HealthEventProduct.farm_id == farm_id,
                HealthEventProduct.health_event_id.in_(list(event_ids)),
                HealthEventProduct.given.is_(True),
                MedicineProductSubstance.substance.in_(list(substances)),
            )
        )
    ).all():
        found.setdefault(int(event_id), set()).add(ref.route_class(route))
    return found


async def early_repeats(
    db: AsyncSession,
    farm_id: int,
    goats: Sequence[Animal],
    given: Mapping[int, Collection[str]],
    *,
    route: str | None,
    on: date,
) -> list[EarlyRepeat]:
    """The goats in the shed a dose on ``on`` would treat again too soon
    (``given``: the substances each gets). A dose whose tick recheck found the
    ticks still there never counts: the treatment it orders is no repeat."""
    shed = {
        goat.id: goat
        for goat in goats
        if goat.status == AnimalStatus.ACTIVE.value
        and goat.current_bucket == Bucket.QUARANTINE.value
    }
    apart = timedelta(days=EARLY_REPEAT_DAYS)
    found: dict[int, EarlyRepeat] = {}
    for kind, substances, injected in _REPEAT_KINDS:
        if injected and ref.route_class(route) != "INJECTION":
            continue
        ids = [goat for goat in shed if set(substances) & set(given.get(goat, ()))]
        doses = await qualifying_doses(db, farm_id, ids, substances, since=on - apart)
        for animal_id, own in doses.items():
            near = [
                dose.day
                for dose in own
                if abs(dose.day - on) < apart and (not injected or dose.route_class == "INJECTION")
            ]
            if near and animal_id not in found:
                last = max(near)
                tag = shed[animal_id].tag_number
                found[animal_id] = EarlyRepeat(animal_id, tag, kind, last, last + apart)
    return [found[animal_id] for animal_id in sorted(found)]


def _organism(task: Task) -> str | None:
    raw = (task.title_args or {}).get("organism")
    return str(raw) if isinstance(raw, str) and raw in ORGANISM_DRUGS else None


def _judge_goat(
    task: Task,
    evidence: TreatmentEvidence,
    goat: Animal,
    doses: Sequence[Dose],
) -> tuple[date | None, Need | None]:
    """Her qualifying dose day for the step, or her need."""
    args = task.title_args or {}
    start = treat_from(task)
    floor = start
    counts = args.get("counts_from")
    own = _iso(counts.get(str(goat.id))) if isinstance(counts, dict) else None
    if own is not None:
        floor = own
    elif evidence.repeat_days is not None:
        repeated = _iso(args.get("treated_after"))
        base = max(
            (dose.day for dose in doses if repeated is not None and start <= dose.day <= repeated),
            default=None,
        )
        if base is not None:
            floor = base + timedelta(days=evidence.repeat_days)
    window = [dose for dose in doses if dose.day >= floor]
    organism = _organism(task)
    allowed = ORGANISM_DRUGS.get(organism or "", frozenset(evidence.substances))
    if not window:
        # The day her next dose is good: never within 14 days of any dose.
        asked = max(floor, start, _iso(args.get("asked_from")) or floor)
        if any(start <= dose.day < floor for dose in doses):
            return None, Need(goat.id, goat.tag_number, NEED_REPEAT_GAP, asked)
        need = NEED_LEFT_OUT_BEFORE if goat.id in left_out_before(task) else NEED_CLASS
        return None, Need(goat.id, goat.tag_number, need, asked)
    matched = [dose for dose in window if dose.substances & allowed]
    if not matched:
        return None, Need(goat.id, goat.tag_number, NEED_ORGANISM, floor)
    if evidence.injection:
        injected = [dose for dose in matched if dose.route_class == "INJECTION"]
        if not injected:
            unknown = any(dose.route_class is None for dose in matched)
            return None, Need(
                goat.id,
                goat.tag_number,
                NEED_ROUTE_UNKNOWN if unknown else NEED_INJECTION,
                floor,
            )
        matched = injected
    return max(dose.day for dose in matched), None


async def coverage(db: AsyncSession, task: Task) -> Coverage:
    """Who the step lists, who is covered and what each other goat needs."""
    evidence = TREATMENT_EVIDENCE.get(task.title_key or "")
    listed = await treatment_listed(db, task)
    if evidence is None:
        return Coverage(tuple(listed), {}, left_out_ids(task), ())
    doses = await qualifying_doses(
        db, task.farm_id, [goat.id for goat in listed], evidence.substances, since=date.min
    )
    return coverage_of(task, listed, doses)


def coverage_of(
    task: Task, listed: Sequence[Animal], doses: Mapping[int, Sequence[Dose]]
) -> Coverage:
    """``coverage`` over doses already read."""
    evidence = TREATMENT_EVIDENCE[task.title_key or ""]
    left = left_out_ids(task)
    covered: dict[int, date] = {}
    needs: list[Need] = []
    for goat in listed:
        if goat.id in left:
            continue
        day, need = _judge_goat(task, evidence, goat, doses.get(goat.id, []))
        if day is not None:
            covered[goat.id] = day
        elif need is not None:
            needs.append(need)
    missing = tuple(goat for goat in listed if goat.id not in covered and goat.id not in left)
    return Coverage(tuple(listed), covered, left, missing, tuple(needs))


async def mange_injection_days(db: AsyncSession, animal: Animal) -> list[date]:
    """R59 (3), IR9: her live farm ivermectin injection days since her first
    live positive skin scraping (the course count; a leave-out or a second
    injection the same day is no treatment)."""
    first = (
        await db.execute(
            select(func.min(AnimalTestSample.sampled_on))
            .join(
                AnimalTestResult,
                (AnimalTestResult.farm_id == AnimalTestSample.farm_id)
                & (AnimalTestResult.sample_id == AnimalTestSample.id),
            )
            .where(
                AnimalTestSample.farm_id == animal.farm_id,
                AnimalTestSample.animal_id == animal.id,
                AnimalTestSample.kind == SKIN_SCRAPING,
                AnimalTestResult.test == TEST_SKIN_SCRAPING,
                AnimalTestResult.result == POSITIVE,
                AnimalTestSample.voided_at.is_(None),
                AnimalTestResult.voided_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if first is None:
        return []
    doses = await qualifying_doses(db, animal.farm_id, [animal.id], ("ivermectin",), since=first)
    return sorted(
        {dose.day for dose in doses.get(animal.id, []) if dose.route_class == "INJECTION"}
    )


# R58, pa-02 (3): what an arrival check finds that treats the whole shed. Itchy,
# crusted skin is the sign of mange (its scraping confirms it, R59).
WARD_SKIN_FINDINGS: frozenset[str] = frozenset({"TICKS", "LICE", "ITCHY_CRUSTED"})


def treatment_record_link(task: Task) -> str | None:
    """The 'Record a treatment' link of a PENDING treatment step: a duty for
    one goat opens her own record; any other opens the quarantine pen's, with
    the duty's own goats ticked (``duty``: a kid born in the shed belongs to no
    purchase batch, and a goat left out stays out). None once nobody is left to
    treat on it: it only waits for its Done."""
    key = task.title_key or ""
    if key not in TREATMENT_EVIDENCE:
        return None
    params = "create=1&type=TREATMENT"
    args = task.title_args or {}
    named = [item for item in args.get("animal_ids", []) if isinstance(item, int)]
    if named and set(named) <= left_out_for_good(args) | treated_already(args):
        return None
    if len(named) == 1:
        return f"/health/new?{params}&animal_id={named[0]}"
    return f"/health/new?{params}&bucket={Bucket.QUARANTINE.value}&duty={task.id}"


__all__ = [
    "EARLY_REPEAT_DAYS",
    "NEED_CLASS",
    "NEED_INJECTION",
    "NEED_LEFT_OUT_BEFORE",
    "NEED_ORGANISM",
    "NEED_REPEAT_GAP",
    "NEED_ROUTE_UNKNOWN",
    "OWNER_LEAVE_OUT_KEYS",
    "TREATMENT_EVIDENCE",
    "WARD_SKIN_FINDINGS",
    "Coverage",
    "Dose",
    "EarlyRepeat",
    "FailedDose",
    "Need",
    "TreatmentEvidence",
    "VoidedDose",
    "coverage",
    "coverage_of",
    "dose_history",
    "early_repeats",
    "left_out_before",
    "left_out_ids",
    "mange_injection_days",
    "qualifying_doses",
    "treat_from",
    "treatment_listed",
    "treatment_record_link",
    "voided_doses",
]
