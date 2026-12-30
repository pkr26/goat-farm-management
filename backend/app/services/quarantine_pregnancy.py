"""A bought doe's pregnancy, read from all its evidence (quarantine-v2 round B,
repair 5; design 5, IR37, IR39, IR40).

Her gestation day decides her drugs, vaccines, pen, feed and kidding watch. It
comes from three places that can disagree: what a person recorded (the
seller's word, the vet), the vet's 'visibly late in pregnancy' tick at arrival
(the look), and the quarantine's scans. This module gives the one reading:

* **Which scans count**: the live PREGNANT ones with a gestation day, taken
  after her last kidding, loss or 'she is not pregnant' of the vet, and not
  before the recorded service. A scan of an ended pregnancy never dates the
  next one.
* **An estimated record follows the scans**: within 8 days of it no date moves
  (a scan's own error); further on than it, it is re-dated at once; more than 8
  days EARLIER than the record, the look or another live scan changes nothing
  until the scan is confirmed ('Is 35 days right?', ``gestation_confirmed``):
  until then the later stage stands and the vet's review is asked. A service on
  or after her purchase disproves the seller's estimate: that record closes
  UNASSESSED (no loss is invented) and the owner records the service. A service
  seen on the farm is never re-dated.
* **No live scan left**: a record a person made says again what that person
  said; one only a scan made closes UNASSESSED, and opens again with the
  corrected scan.
* **The look** ends only on evidence, never on a Done or the seller's word.

Every change is written to breeding_record_audit, and the record's open duties
are planned again for the new date. The person's own statement is carried in the
audit (``previous_values.person``), so the reading depends only on the facts,
never on the order they were entered in (IR24).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Animal,
    AnimalStatus,
    AnimalTestResult,
    AnimalTestSample,
    BreedingAuditAction,
    BreedingOutcome,
    BreedingRecord,
    BreedingRecordAudit,
    Farm,
    KiddingRecord,
    PregnancyConfirmedBy,
    QuarantineFinding,
    QuarantineGoatCheck,
    QuarantineInspection,
    Task,
    TaskStatus,
    expected_kidding_date,
)
from ..models.quarantine_results import (
    INSPECTION_ARRIVAL,
    LATE_PREGNANT_FINDING,
    NOT_SURE,
    OPEN,
    PREGNANT,
    SAMPLE_FAILED,
    TEST_PREGNANCY_SCAN,
)
from ..models.species import GOAT_PROFILE
from ..utils import add_months
from .quarantine_facts import Facts
from .quarantine_steps import free_goats, quarantine_dob, system_skip
from .quarantine_wants import (
    ARRIVAL_LATE_PREGNANT,
    OPEN_BUT_ARRIVAL_LATE_PREGNANT,
    OPEN_BUT_RECORDED_PREGNANT,
    RECORDS_CONFLICT,
    SCAN_MUCH_EARLIER,
    Want,
)
from .test_results import RECORD_PREGNANCY_OWNER_KEY, SCAN_REVIEW_KEY
from .vaccine_deferrals import LatePregnantLook

# The error of a fetal-age scan in does (4.4-7.7 days in the same does it was
# fitted on: pmc.ncbi.nlm.nih.gov/articles/PMC13808480; for the vet's sign-off,
# docs/clinical-signoff.md).
SCAN_TOLERANCE = timedelta(days=8)
# The look means gestation day 100 or later on the check's day (Q14).
LOOK_GESTATION_DAY = GOAT_PROFILE.pregnancy_late_day
# A scan that has her served younger than this is checked before it dates her
# (MSD: puberty in does at 6-8 months); the vet may confirm it.
SERVED_YOUNG_MONTHS = 6
SCAN_SIRE_NOTE = "Seller's or off-farm buck (quarantine scan)"
RE_DATED_REASON = "Re-dated by a quarantine scan"
SCAN_GONE_REASON = "The scan that recorded this pregnancy was corrected"
SERVED_HERE_REASON = "A scan puts the service after her purchase"
RESTORED_REASON = "The scan that changed it was corrected: as it was recorded"
# The two closes this module itself may open again.
_CLOSED_BY_A_SCAN: frozenset[str] = frozenset({SCAN_GONE_REASON, SERVED_HERE_REASON})
_OPEN = (BreedingOutcome.PENDING.value, BreedingOutcome.CONFIRMED_PREGNANT.value)
_CONFIRMED = BreedingOutcome.CONFIRMED_PREGNANT.value


@dataclass(frozen=True)
class Scan:
    """One result of a pregnancy scan of hers, voided ones included."""

    result_id: int
    sample_id: int
    on: date
    result: str
    live: bool
    conflict: bool
    gestation_day: int | None
    confirmed: bool
    kid_count: int | None
    record_id: int | None

    @property
    def service(self) -> date | None:
        if self.gestation_day is None:
            return None
        return self.on - timedelta(days=self.gestation_day)


@dataclass(frozen=True)
class Said:
    """What a person recorded about her pregnancy."""

    service: date
    kid_count: int | None
    confirmed_on: date
    confirmed_by: str | None

    def values(self) -> dict[str, object]:
        return {
            "breeding_date": self.service.isoformat(),
            "kid_count_detected": self.kid_count,
            "confirmed_on": self.confirmed_on.isoformat(),
            "confirmed_by": self.confirmed_by,
        }

    @staticmethod
    def read(raw: object) -> Said | None:
        if not isinstance(raw, dict):
            return None
        kids, by = raw.get("kid_count_detected"), raw.get("confirmed_by")
        return Said(
            date.fromisoformat(str(raw["breeding_date"])),
            kids if isinstance(kids, int) else None,
            date.fromisoformat(str(raw["confirmed_on"])),
            str(by) if by is not None else None,
        )


@dataclass
class Story:
    """Everything recorded about one doe's pregnancies."""

    records: list[BreedingRecord] = field(default_factory=list)
    kidded: dict[int, date] = field(default_factory=dict)
    kiddings: list[date] = field(default_factory=list)
    audits: dict[int, list[BreedingRecordAudit]] = field(default_factory=dict)
    scans: list[Scan] = field(default_factory=list)
    # The live arrival check that ticked her visibly late pregnant: its id and
    # day, and the day the vet said the look was wrong.
    look: tuple[int, date] | None = None
    look_cleared: date | None = None
    # Another request holds one of her breeding rows (``load_stories(lock)``).
    busy: bool = False

    @property
    def losses(self) -> list[date]:
        return [row.loss_date for row in self.records if row.loss_date is not None]

    @property
    def not_pregnant(self) -> list[date]:
        """The days the vet said a recorded pregnancy never was."""
        return [
            row.evidence_date
            for rows in self.audits.values()
            for row in rows
            if row.to_outcome == BreedingOutcome.UNASSESSED.value
            and row.reason not in _CLOSED_BY_A_SCAN
        ]

    @property
    def ended(self) -> date:
        """Her last kidding or loss, or the vet's 'she is not pregnant': a
        scan on or before that day dates nothing after it."""
        return max([*self.kiddings, *self.losses, *self.not_pregnant], default=date.min)

    @property
    def open_record(self) -> BreedingRecord | None:
        """Her service or pregnancy with no kidding yet, the latest."""
        found = [row for row in self.records if row.outcome in _OPEN and row.id not in self.kidded]
        return max(found, key=lambda row: row.id) if found else None

    def closed_by_a_scan(self) -> BreedingRecord | None:
        """The last estimated record a scan alone closed, its scans not ended
        since."""
        for row in sorted(self.records, key=lambda item: -item.id):
            rows = self.audits.get(row.id, [])
            if (
                row.outcome == BreedingOutcome.UNASSESSED.value
                and row.service_date_estimated
                and rows
                and rows[-1].reason in _CLOSED_BY_A_SCAN
                and rows[-1].evidence_date > self.ended
            ):
                return row
        return None

    def person(self, record: BreedingRecord) -> Said | None:
        """What a person had recorded on it (None: only a scan made it)."""
        rows = self.audits.get(record.id, [])
        if rows and "person" in (rows[-1].previous_values or {}):
            return Said.read(rows[-1].previous_values.get("person"))
        if record.external_sire_note == SCAN_SIRE_NOTE or record.ultrasound_result_date is None:
            return None
        return Said(
            record.breeding_date,
            record.kid_count_detected,
            record.ultrasound_result_date,
            record.confirmed_by,
        )

    def dating_scans(self, since: date) -> list[Scan]:
        """The live PREGNANT scans that date the pregnancy that is on."""
        return sorted(
            (
                scan
                for scan in self.scans
                if scan.live
                and not scan.conflict
                and scan.result == PREGNANT
                and scan.service is not None
                and scan.on > self.ended
                and scan.on >= since
            ),
            key=lambda scan: (scan.on, scan.sample_id),
        )

    @property
    def late_since(self) -> date | None:
        """The look, as the latest day her service can have been."""
        if self.look is None:
            return None
        return self.look[1] - timedelta(days=LOOK_GESTATION_DAY)


async def load_stories(
    db: AsyncSession, farm_id: int, doe_ids: Collection[int], *, lock: bool = False
) -> dict[int, Story]:
    """These does' stories, in a fixed number of statements (``lock``: their
    breeding rows are held, never waited for)."""
    ids = sorted(set(doe_ids))
    stories = {doe_id: Story() for doe_id in ids}
    if not ids:
        return stories
    wanted = (
        select(BreedingRecord)
        .where(BreedingRecord.farm_id == farm_id, BreedingRecord.doe_id.in_(ids))
        .order_by(BreedingRecord.id)
    )
    if lock:
        wanted = wanted.with_for_update(skip_locked=True).execution_options(populate_existing=True)
    for record in (await db.execute(wanted)).scalars():
        stories[record.doe_id].records.append(record)
    if lock:
        every = await db.execute(
            select(BreedingRecord.doe_id, func.count())
            .where(BreedingRecord.farm_id == farm_id, BreedingRecord.doe_id.in_(ids))
            .group_by(BreedingRecord.doe_id)
        )
        for doe_id, count in every.all():
            stories[int(doe_id)].busy = len(stories[int(doe_id)].records) != count
    for doe_id, record_id, on in (
        await db.execute(
            select(
                KiddingRecord.doe_id, KiddingRecord.breeding_record_id, KiddingRecord.date
            ).where(KiddingRecord.farm_id == farm_id, KiddingRecord.doe_id.in_(ids))
        )
    ).all():
        stories[int(doe_id)].kiddings.append(on)
        if record_id is not None:
            stories[int(doe_id)].kidded[int(record_id)] = on
    for doe_id, audit in (
        await db.execute(
            select(BreedingRecord.doe_id, BreedingRecordAudit)
            .join(
                BreedingRecordAudit,
                and_(
                    BreedingRecordAudit.farm_id == BreedingRecord.farm_id,
                    BreedingRecordAudit.breeding_record_id == BreedingRecord.id,
                ),
            )
            .where(
                BreedingRecord.farm_id == farm_id,
                BreedingRecord.doe_id.in_(ids),
                BreedingRecordAudit.action == BreedingAuditAction.RESULT_CORRECTED.value,
            )
            .order_by(BreedingRecordAudit.id)
        )
    ).all():
        stories[int(doe_id)].audits.setdefault(audit.breeding_record_id, []).append(audit)
    for sample, result in (
        await db.execute(
            select(AnimalTestSample, AnimalTestResult)
            .join(
                AnimalTestResult,
                and_(
                    AnimalTestResult.farm_id == AnimalTestSample.farm_id,
                    AnimalTestResult.sample_id == AnimalTestSample.id,
                ),
            )
            .where(
                AnimalTestSample.farm_id == farm_id,
                AnimalTestSample.animal_id.in_(ids),
                AnimalTestResult.test == TEST_PREGNANCY_SCAN,
            )
            .order_by(AnimalTestSample.sampled_on, AnimalTestResult.id)
        )
    ).all():
        stories[int(sample.animal_id)].scans.append(
            Scan(
                result.id,
                sample.id,
                sample.sampled_on,
                result.result,
                sample.voided_at is None and result.voided_at is None,
                # More kids than a goat carries: no record can take it.
                sample.outcome_note is not None
                or (result.kid_count is not None and _fits(result.kid_count) is None),
                result.gestation_day,
                bool(result.gestation_confirmed),
                result.kid_count,
                result.breeding_record_id,
            )
        )
    await _load_looks(db, farm_id, stories)
    return stories


async def _load_looks(db: AsyncSession, farm_id: int, stories: Mapping[int, Story]) -> None:
    """The live arrival checks that ticked these does visibly late pregnant,
    with the vet's clearance of the look (one statement)."""
    checked, looked = QuarantineInspection, QuarantineGoatCheck
    for doe_id, check_id, on, cleared in (
        await db.execute(
            select(
                looked.animal_id,
                checked.id,
                checked.inspected_on,
                func.max(QuarantineFinding.cleared_on),
            )
            .join(
                checked,
                and_(checked.farm_id == looked.farm_id, checked.id == looked.inspection_id),
            )
            .outerjoin(
                QuarantineFinding,
                and_(
                    QuarantineFinding.farm_id == looked.farm_id,
                    QuarantineFinding.inspection_id == checked.id,
                    QuarantineFinding.animal_id == looked.animal_id,
                    QuarantineFinding.kind == LATE_PREGNANT_FINDING,
                    QuarantineFinding.voided_at.is_(None),
                ),
            )
            .where(
                looked.farm_id == farm_id,
                looked.animal_id.in_(sorted(stories) or [0]),
                looked.visibly_late_pregnant.is_(True),
                checked.kind == INSPECTION_ARRIVAL,
                checked.voided_at.is_(None),
            )
            .group_by(looked.animal_id, checked.id, checked.inspected_on)
            .order_by(checked.inspected_on, checked.id)
        )
    ).all():
        story = stories[int(doe_id)]
        story.look, story.look_cleared = (int(check_id), on), cleared


# ---------------------------------------------------------------------------
# The look
# ---------------------------------------------------------------------------
def judged_look(story: Story) -> LatePregnantLook | None:
    """Her look and what ended it (IR39): the first evidence after the check,
    and whether it shows she never was late."""
    if story.look is None:
        return None
    on = story.look[1]
    latest = (story.late_since or on) + SCAN_TOLERANCE
    found: list[tuple[date, bool]] = [
        (day, False) for day in (*story.kiddings, *story.losses) if day >= on
    ]
    for scan in story.scans:
        if not scan.live or scan.on <= on:
            continue
        if scan.result == OPEN:
            found.append((scan.on, True))
        elif scan.result == PREGNANT and scan.service is not None and not scan.conflict:
            if scan.service <= latest:
                found.append((scan.on, False))
            elif scan.confirmed:
                found.append((scan.on, True))
    by_a_scan = {scan.record_id for scan in story.scans if scan.record_id is not None}
    for record in story.records:
        result_on = record.ultrasound_result_date
        if record.outcome == BreedingOutcome.FAILED.value and result_on and result_on > on:
            found.append((result_on, True))
        if record.outcome not in (_CONFIRMED, BreedingOutcome.ABORTED.value) or result_on is None:
            continue
        if not record.service_date_estimated:
            if record.breeding_date > on:
                found.append((record.breeding_date, False))
            continue
        said = story.person(record) if record.id in by_a_scan else None
        by = said.confirmed_by if said is not None else record.confirmed_by
        day = said.confirmed_on if said is not None else result_on
        service = said.service if said is not None else record.breeding_date
        if record.id in by_a_scan and said is None:
            # Only a scan made it: the scan itself is the evidence.
            continue
        if by == PregnancyConfirmedBy.SELLER_WORD.value:
            continue
        if day > on or (day == on and by is not None):
            found.append((day, service > latest))
    found.extend((day, True) for day in story.not_pregnant if day >= on)
    if story.look_cleared is not None:
        found.append((story.look_cleared, True))
    if not found:
        return LatePregnantLook(on)
    ended_on, wrong = min(found, key=lambda item: (item[0], item[1]))
    return LatePregnantLook(on, ended_on, wrong)


async def late_pregnant_looks(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int]
) -> dict[int, LatePregnantLook]:
    """The females the vet marked visibly late pregnant on their live arrival
    check, each with the evidence that ended the look (``judged_look``). One
    statement while no doe of these has one."""
    ids = sorted(set(animal_ids))
    if not ids:
        return {}
    looked = {doe_id: Story() for doe_id in ids}
    await _load_looks(db, farm_id, looked)
    marked = [doe_id for doe_id, story in looked.items() if story.look is not None]
    if not marked:
        return {}
    stories = await load_stories(db, farm_id, marked)
    return {
        doe_id: look
        for doe_id, story in stories.items()
        if (look := judged_look(story)) is not None
    }


# ---------------------------------------------------------------------------
# What the scans say
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Reading:
    """What her estimated record should say: a pregnancy served on ``service``
    (None: she has none of it), and the scan that questions it, with why."""

    service: date | None
    kid_count: int | None = None
    confirmed_on: date | None = None
    confirmed_by: str | None = None
    by: Scan | None = None
    served_here: Scan | None = None
    question: tuple[str, Scan] | None = None


def _as_said(said: Said | None, question: tuple[str, Scan] | None = None) -> Reading:
    if said is None:
        return Reading(None, question=question)
    return Reading(
        said.service, said.kid_count, said.confirmed_on, said.confirmed_by, question=question
    )


def read_scans(doe: Animal, story: Story, said: Said | None) -> Reading:
    """The one reading of her live scans over what a person said (see the
    module docstring)."""
    scans = story.dating_scans(said.service if said is not None else date.min)
    if not scans:
        return _as_said(said)
    confirmed = [scan for scan in scans if scan.confirmed]
    chosen = confirmed[-1] if confirmed else min(scans, key=lambda scan: scan.service or date.max)
    question: tuple[str, Scan] | None = None
    if confirmed:
        # A later scan that finds her more than 8 days further on than the
        # confirmed one: two live scans disagree, and the later stage stands.
        further = [
            scan
            for scan in scans[scans.index(chosen) + 1 :]
            if (scan.service or date.max) < (chosen.service or date.min) - SCAN_TOLERANCE
        ]
        if further:
            chosen = min(further, key=lambda scan: scan.service or date.max)
            question = (RECORDS_CONFLICT, chosen)
    service = chosen.service or chosen.on
    if not confirmed:
        # The one that puts her earliest in pregnancy, against everything else.
        earliest = max(scans, key=lambda scan: scan.service or date.min)
        known = [scan.service for scan in scans if scan.service is not None]
        known += [said.service] if said is not None else []
        look = judged_look(story)
        if look is not None and look.ended_on is None and story.late_since is not None:
            known.append(story.late_since)
        if (earliest.service or date.min) > min(known) + SCAN_TOLERANCE:
            question = (SCAN_MUCH_EARLIER, earliest)
        dob = quarantine_dob(doe)
        if dob is not None and service < add_months(dob, SERVED_YOUNG_MONTHS):
            return _as_said(said, (RECORDS_CONFLICT, chosen))
    dated = Reading(
        service,
        chosen.kid_count,
        chosen.on,
        PregnancyConfirmedBy.SCAN.value,
        by=chosen,
        question=question,
    )
    bought = doe.purchase_date
    own_service = said is not None and bought is not None and said.service >= bought
    if bought is not None and service >= bought and not own_service:
        if said is not None and not confirmed and service > said.service + SCAN_TOLERANCE:
            return _as_said(said, (SCAN_MUCH_EARLIER, chosen))
        return Reading(None, served_here=chosen, question=question)
    if said is None:
        return dated
    if abs(service - said.service) <= SCAN_TOLERANCE:
        return Reading(
            said.service,
            chosen.kid_count if chosen.kid_count is not None else said.kid_count,
            said.confirmed_on,
            said.confirmed_by,
            by=chosen,
            question=question,
        )
    if service > said.service and not chosen.confirmed:
        return _as_said(said, question or (SCAN_MUCH_EARLIER, chosen))
    return dated


# ---------------------------------------------------------------------------
# Writing it
# ---------------------------------------------------------------------------
def _audit(
    record: BreedingRecord,
    to_outcome: str,
    on: date,
    reason: str,
    actor_id: int | None,
    said: Said | None,
) -> BreedingRecordAudit:
    result_on, kidding_on = record.ultrasound_result_date, record.expected_kidding_date
    return BreedingRecordAudit(
        farm_id=record.farm_id,
        breeding_record_id=record.id,
        action=BreedingAuditAction.RESULT_CORRECTED.value,
        from_outcome=record.outcome,
        to_outcome=to_outcome,
        evidence_date=on,
        reason=reason,
        previous_values={
            "breeding_date": record.breeding_date.isoformat(),
            "kid_count_detected": record.kid_count_detected,
            "confirmed_on": result_on.isoformat() if result_on is not None else None,
            "confirmed_by": record.confirmed_by,
            "expected_kidding_date": kidding_on.isoformat() if kidding_on is not None else None,
            "person": said.values() if said is not None else None,
        },
        actor_id=actor_id,
    )


async def drop_record_duties(db: AsyncSession, record: BreedingRecord, reason: str) -> None:
    """Skip the PENDING duties planned for a date (or a pregnancy) that no
    longer stands; one another request holds is skipped by the next settle."""
    for task in (
        await db.execute(
            select(Task)
            .where(
                Task.farm_id == record.farm_id,
                Task.breeding_record_id == record.id,
                Task.status == TaskStatus.PENDING.value,
            )
            .order_by(Task.id)
            .with_for_update(skip_locked=True)
        )
    ).scalars():
        system_skip(task, reason)
    await db.flush()


async def date_record(
    db: AsyncSession,
    record: BreedingRecord,
    doe: Animal,
    reading: Reading,
    *,
    day: date,
    reason: str,
    actor_id: int | None,
    said: Said | None,
) -> None:
    """The record says ``reading`` from now on, with an audit row; its duties
    and her pen follow the new date."""
    from .breeding import plan_pregnancy_again

    service, confirmed_on = reading.service, reading.confirmed_on
    if service is None or confirmed_on is None:
        return
    db.add(_audit(record, _CONFIRMED, confirmed_on, reason, actor_id, said))
    moved = record.outcome != _CONFIRMED or service != record.breeding_date
    record.outcome = _CONFIRMED
    record.breeding_date = service
    record.pregnant = True
    record.ultrasound_done = True
    record.ultrasound_date = confirmed_on
    record.ultrasound_result_date = confirmed_on
    record.kid_count_detected = _fits(reading.kid_count)
    record.confirmed_by = reading.confirmed_by
    record.expected_kidding_date = expected_kidding_date(service)
    await db.flush()
    if moved:
        await drop_record_duties(db, record, reason)
        await plan_pregnancy_again(db, record, doe, day=day)


async def close_record(
    db: AsyncSession,
    record: BreedingRecord,
    doe: Animal,
    *,
    on: date,
    day: date,
    reason: str,
    actor_id: int | None,
    said: Said | None,
) -> None:
    """She was never known to be pregnant with it: UNASSESSED, no loss."""
    from .breeding import leave_pregnancy_pen_duty

    db.add(_audit(record, BreedingOutcome.UNASSESSED.value, on, reason, actor_id, said))
    record.outcome = BreedingOutcome.UNASSESSED.value
    record.pregnant = None
    record.ultrasound_done = False
    record.ultrasound_result_date = None
    record.kid_count_detected = None
    record.expected_kidding_date = None
    await db.flush()
    await drop_record_duties(db, record, reason)
    await leave_pregnancy_pen_duty(db, doe, day=day)


def _fits(kid_count: int | None) -> int | None:
    """A scan may count more kids than a goat record holds: kept on the scan."""
    if kid_count is None or not 1 <= kid_count <= GOAT_PROFILE.max_litter_size:
        return None
    return kid_count


async def settle_pregnancies(
    db: AsyncSession,
    farm: Farm,
    does: Sequence[Animal],
    *,
    day: date,
    actor_id: int | None,
) -> set[int]:
    """Each ACTIVE doe's estimated record says what her live scans and what a
    person said say (see the module docstring). Returns the does whose record
    changed. A doe another request holds waits for the next settle."""
    active = [doe for doe in does if doe.status == AnimalStatus.ACTIVE.value and doe.sex == "F"]
    if not active:
        return set()
    free = await free_goats(db, farm.id, [doe.id for doe in active])
    stories = await load_stories(db, farm.id, [doe.id for doe in active], lock=True)
    changed: set[int] = set()
    for doe in sorted(active, key=lambda goat: goat.id):
        story = stories[doe.id]
        if story.busy or doe.id not in free or not story.scans:
            continue
        if await _settle_one(db, farm, doe, story, day, actor_id):
            changed.add(doe.id)
    return changed


async def _settle_one(
    db: AsyncSession, farm: Farm, doe: Animal, story: Story, day: date, actor_id: int | None
) -> bool:
    record = story.open_record
    if record is not None and not record.service_date_estimated:
        return False
    if record is None:
        record = story.closed_by_a_scan()
    if record is None:
        return await _record_from_scan(db, farm, doe, story, day, actor_id)
    said = story.person(record)
    reading = read_scans(doe, story, said)
    if reading.by is not None and await _refused(db, farm, doe, record, reading):
        reading = _as_said(said, (RECORDS_CONFLICT, reading.by))
    if reading.service is None:
        if record.outcome != _CONFIRMED:
            return False
        reason = SERVED_HERE_REASON if reading.served_here is not None else SCAN_GONE_REASON
        on = reading.served_here.on if reading.served_here is not None else _last_scan(story, day)
        await close_record(
            db, record, doe, on=on, day=day, reason=reason, actor_id=actor_id, said=said
        )
        return True
    says = (record.breeding_date, record.kid_count_detected, record.ultrasound_result_date)
    wants = (reading.service, _fits(reading.kid_count), reading.confirmed_on)
    changed = record.outcome != _CONFIRMED or says != wants
    if changed:
        reason = RE_DATED_REASON if reading.by is not None else RESTORED_REASON
        await date_record(
            db, record, doe, reading, day=day, reason=reason, actor_id=actor_id, said=said
        )
    await _link(db, story, record)
    return changed


def _last_scan(story: Story, day: date) -> date:
    return max((scan.on for scan in story.scans), default=day)


async def _refused(
    db: AsyncSession, farm: Farm, doe: Animal, record: BreedingRecord, reading: Reading
) -> bool:
    """Whether the recorder's own rules refuse this date for her."""
    from .breeding import check_estimated_service

    if reading.service is None or reading.confirmed_on is None:
        return False
    if reading.service == record.breeding_date:
        return False
    try:
        await check_estimated_service(
            db,
            farm.id,
            doe,
            None,
            estimated_service_date=reading.service,
            confirmed_on=reading.confirmed_on,
            recorded_on=reading.confirmed_on,
            except_record_id=record.id,
        )
    except ValueError:
        return True
    return False


async def _link(db: AsyncSession, story: Story, record: BreedingRecord) -> None:
    """The scans that date this record name it (written once)."""
    ids = [
        scan.result_id
        for scan in story.dating_scans(date.min)
        if scan.record_id is None and scan.on >= record.breeding_date
    ]
    if not ids:
        return
    for result in (
        await db.execute(
            select(AnimalTestResult).where(
                AnimalTestResult.farm_id == record.farm_id, AnimalTestResult.id.in_(ids)
            )
        )
    ).scalars():
        result.breeding_record_id = record.id
    await db.flush()


async def _record_from_scan(
    db: AsyncSession, farm: Farm, doe: Animal, story: Story, day: date, actor_id: int | None
) -> bool:
    """No pregnancy is recorded: a scan that dates one before her purchase
    records it (the seller's or an off-farm buck)."""
    from .breeding import UNRECORDED_SERVICE_BUCKETS, record_unrecorded_service_pregnancy

    reading = read_scans(doe, story, None)
    if reading.service is None or reading.confirmed_on is None:
        return False
    if doe.current_bucket not in UNRECORDED_SERVICE_BUCKETS:
        return False
    try:
        async with db.begin_nested():
            record = await record_unrecorded_service_pregnancy(
                db,
                farm,
                doe,
                None,
                estimated_service_date=reading.service,
                confirmed_on=reading.confirmed_on,
                recorded_on=day,
                kid_count=_fits(reading.kid_count),
                external_sire_note=SCAN_SIRE_NOTE,
                external_sire_breed=None,
                has_open_breeding=False,
                created_by_id=actor_id,
                confirmed_by=PregnancyConfirmedBy.SCAN.value,
            )
    except ValueError:
        return False
    await _link(db, story, record)
    return True


# ---------------------------------------------------------------------------
# What it asks of people
# ---------------------------------------------------------------------------
def _review(doe: Animal, problem: str, on: date, cause: str) -> Want:
    args: dict[str, object] = {"problem": problem}
    if doe.purchase_batch_id is not None:
        # Her batch's page answers it (api/_shared.task_action_url).
        args["batch_id"] = doe.purchase_batch_id
    return Want(SCAN_REVIEW_KEY, doe.id, on, (cause,), args, problem)


async def pregnancy_wants(db: AsyncSession, facts: Facts) -> list[Want]:
    """The vet's reviews and the owner's own duty (see the module docstring)."""
    does = [
        goat.id
        for goat in facts.animals.values()
        if goat.id in facts.read and goat.sex == "F" and goat.status == AnimalStatus.ACTIVE.value
    ]
    stories = await load_stories(db, facts.farm_id, does)
    wants: list[Want] = []
    for doe_id in does:
        story = stories[doe_id]
        if story.scans or story.look is not None:
            wants.extend(_wants_of(facts.animals[doe_id], story))
    return wants


def _wants_of(doe: Animal, story: Story) -> list[Want]:
    found: list[Want] = []
    read = [
        scan for scan in story.scans if scan.live and scan.result not in (NOT_SURE, SAMPLE_FAILED)
    ]
    for scan in read:
        if scan.conflict:
            cause = f"result:{scan.result_id}"
            found.append(_review(doe, RECORDS_CONFLICT, scan.on, cause))
    if found:
        return found[-1:]
    record = story.open_record
    recorded = record is not None and record.outcome == _CONFIRMED
    question: tuple[str, Scan] | None = None
    served_here: Scan | None = None
    if record is None or record.service_date_estimated:
        said = story.person(record) if record is not None else None
        reading = read_scans(doe, story, said)
        question, served_here = reading.question, reading.served_here
        if (
            question is None
            and reading.by is not None
            and reading.service is not None
            and (record is None or abs(record.breeding_date - reading.service) > SCAN_TOLERANCE)
        ):
            # Her record could not follow the scan: the date is refused.
            question = (RECORDS_CONFLICT, reading.by)
    else:
        scans = story.dating_scans(record.breeding_date)
        far = [
            scan
            for scan in scans
            if scan.service is not None
            and abs(scan.service - record.breeding_date) > SCAN_TOLERANCE
        ]
        question = (RECORDS_CONFLICT, far[-1]) if far else None
    if question is not None:
        problem, scan = question
        found.append(_review(doe, problem, scan.on, f"result:{scan.result_id}"))
    elif served_here is not None and record is None:
        service = served_here.service or served_here.on
        found.append(
            Want(
                RECORD_PREGNANCY_OWNER_KEY,
                doe.id,
                served_here.on,
                (f"result:{served_here.result_id}",),
                {"service_date": service.isoformat()},
            )
        )
    found.extend(_look_wants(doe, story, read, question is not None))
    last = read[-1] if read else None
    if last is not None and last.result == OPEN and recorded and record is not None:
        said_on = record.ultrasound_result_date
        if said_on is not None and said_on <= last.on and last.on > story.ended:
            cause = f"result:{last.result_id}"
            found.append(_review(doe, OPEN_BUT_RECORDED_PREGNANT, last.on, cause))
    return found


def _look_wants(doe: Animal, story: Story, read: Sequence[Scan], questioned: bool) -> list[Want]:
    """The vet records how far on she is, or that she is not late."""
    look = judged_look(story)
    if look is None or story.look is None:
        return []
    record = story.open_record
    recorded = record is not None and record.outcome == _CONFIRMED
    cause = f"inspection:{story.look[0]}"
    if look.ended_on is None:
        late = (
            recorded
            and record is not None
            and record.breeding_date <= (look.on - timedelta(days=LOOK_GESTATION_DAY))
        )
        if late or questioned:
            return []
        return [_review(doe, ARRIVAL_LATE_PREGNANT, look.on, cause)]
    if not look.wrong or recorded or story.look_cleared is not None:
        return []
    empty = next((scan for scan in read if scan.result == OPEN and scan.on == look.ended_on), None)
    if empty is None:
        return []
    return [_review(doe, OPEN_BUT_ARRIVAL_LATE_PREGNANT, empty.on, f"result:{empty.result_id}")]


async def confirm_below(
    db: AsyncSession, farm_id: int, doe_ids: Collection[int], on: date
) -> dict[int, int]:
    """{doe: a gestation day under this one, on ``on``, must be confirmed}: more
    than 8 days earlier than her record, the look or another live scan
    (IR40)."""
    found: dict[int, int] = {}
    for doe_id, story in (await load_stories(db, farm_id, doe_ids)).items():
        services = [
            scan.service
            for scan in story.dating_scans(date.min)
            if scan.service is not None and scan.on != on
        ]
        record = story.open_record
        if record is not None and record.outcome == _CONFIRMED:
            services.append(record.breeding_date)
        look = judged_look(story)
        if look is not None and look.ended_on is None and story.late_since is not None:
            services.append(story.late_since)
        if services:
            day = (on - min(services)).days - SCAN_TOLERANCE.days
            if day > 1:
                found[doe_id] = day
    return found


async def unconfirmed_scans(
    db: AsyncSession, farm_id: int, doe_ids: Collection[int]
) -> dict[int, Scan]:
    """{doe: her live scan that dates nothing until it is confirmed}."""
    does = {
        doe.id: doe
        for doe in (
            await db.execute(
                select(Animal).where(
                    Animal.farm_id == farm_id, Animal.id.in_(sorted(set(doe_ids)) or [0])
                )
            )
        ).scalars()
    }
    found: dict[int, Scan] = {}
    for doe_id, story in (await load_stories(db, farm_id, does)).items():
        record = story.open_record
        if record is not None and not record.service_date_estimated:
            continue
        said = story.person(record) if record is not None else None
        question = read_scans(does[doe_id], story, said).question
        if question is not None and question[0] == SCAN_MUCH_EARLIER:
            found[doe_id] = question[1]
    return found


async def correct_estimate(
    db: AsyncSession,
    record: BreedingRecord,
    doe: Animal,
    *,
    gestation_day: int | None,
    seen_on: date,
    vet: str,
    reason: str,
    day: date,
    actor_id: int,
) -> None:
    """The vet's correction of an estimated pregnancy ('The estimate was
    wrong'): her gestation day as he saw it, or that she is not pregnant
    (``gestation_day`` None: closed UNASSESSED, no loss). His word is what a
    person recorded from now on. ValueError when the recorder's own rules
    refuse the date."""
    from .breeding import check_estimated_service

    if not record.service_date_estimated:
        raise ValueError("Only a pregnancy recorded from an estimate can be corrected here")
    if record.outcome != _CONFIRMED:
        raise ValueError("This pregnancy is already closed")
    words = f"{reason} (vet: {vet})"
    if gestation_day is None:
        await close_record(
            db, record, doe, on=seen_on, day=day, reason=words, actor_id=actor_id, said=None
        )
        return
    service = seen_on - timedelta(days=gestation_day)
    await check_estimated_service(
        db,
        record.farm_id,
        doe,
        None,
        estimated_service_date=service,
        confirmed_on=seen_on,
        recorded_on=day,
        except_record_id=record.id,
    )
    said = Said(service, record.kid_count_detected, seen_on, PregnancyConfirmedBy.VET.value)
    reading = Reading(service, said.kid_count, seen_on, said.confirmed_by)
    await date_record(db, record, doe, reading, day=day, reason=words, actor_id=actor_id, said=said)


__all__ = [
    "SCAN_TOLERANCE",
    "Reading",
    "Scan",
    "Story",
    "confirm_below",
    "correct_estimate",
    "judged_look",
    "late_pregnant_looks",
    "load_stories",
    "pregnancy_wants",
    "read_scans",
    "settle_pregnancies",
    "unconfirmed_scans",
]
