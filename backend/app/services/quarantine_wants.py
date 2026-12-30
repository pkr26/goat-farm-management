"""What each goat still needs in quarantine (quarantine-v2 round B, repair 5).

Pure rules over the evidence services/quarantine_facts read. ``all_wants``
returns one ``Want`` per thing one goat (or a batch, or the farm) still needs:
the next sample of a chain, the next treatment, a vet's look, a report. The
same facts give the same wants whatever order they were entered in and however
often they were corrected (IR24): no rule reads who booked a duty or when.

A want names its causes (the rows that ask for it) and the first day the
evidence asks it (``due_from``). services/quarantine_settle makes the duties
say exactly what is wanted.

**What a person decided.** A skip with a reason, a leave-out and a vet duty's
Done answer FACTS, never a row: ``identities`` says which fact a cause stands
for, so a corrected entry of the same fact asks nothing again and a new
finding always does (IR34). The last word about a goat stands (``last_word``).
A leave-out with no day answers one treatment of the shed, never the course:
its repeat asks about her again, with the reason (``left_out_before``). A dose
given to her since says otherwise, and her course goes on.

**A treatment the ticks survived** (R60, repair 7). A failed recheck owes the
goats of that treatment the same one again, from the day the ticks were found
alive, on the shed's own duty: one dip owed is one duty. Its words name the drug
that failed and the farm's next one. Nobody else is asked for it, and a goat left
out of the failed treatment stays out of the one given again.

=====================  ====================================================
a cause                the fact it stands for
=====================  ====================================================
``result:<id>``        the sample, its test, outcome and organism (a scan:
                       its gestation day); an unreadable one, the ask it
                       left unanswered
``sample:<id>``        a missed or voided sample: the ask it left unanswered
``inspection:<id>``    the goat and what was seen or found on her; a batch
                       answer, the answer
``step:<id>``          its own causes
``tick:<id>``          a tick check of the shed whose recheck failed
=====================  ====================================================
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from ..models import AnimalStatus, Task, TaskStatus, quarantine_step_due
from ..models.helpers import (
    QUARANTINE_FEMALE_SEPARATION_AGE_MONTHS,
    QUARANTINE_MALE_SEPARATION_AGE_MONTHS,
)
from ..models.medicine_reference import ACARICIDES
from ..models.quarantine_results import (
    BLOOD_SMEAR,
    CONFIRMATION_TESTS,
    FINDINGS_NEEDING_CLEARANCE,
    INSPECTION_ARRIVAL,
    INVESTIGATION_OPEN,
    JOHNES_FAECES,
    NEGATIVE,
    NOT_SURE,
    POSITIVE,
    PREGNANCY_SCAN,
    SAMPLE_FAILED,
    SERUM,
    SKIN_SCRAPING,
    TEST_BLOOD_SMEAR,
    TEST_JOHNES_ELISA,
    TEST_JOHNES_PCR,
    TEST_PREGNANCY_SCAN,
    TEST_RBPT,
    TEST_SKIN_SCRAPING,
)
from ..models.species import GOAT_PROFILE
from ..utils import add_months
from .bars import last_shared_day
from .brucellosis_case import CLOSED_POSITIVE, LEFT_HERD, Episode, next_ask
from .kidding import KID_SCOURS_COCCIDIOSTAT_MAX_AGE_MONTHS, KID_SCOURS_COCCIDIOSTAT_MIN_AGE_DAYS
from .quarantine_facts import HORIZON_DAYS, Facts, named_goats
from .quarantine_steps import quarantine_dob, task_sources
from .quarantine_treatments import (
    ORGANISM_DRUGS,
    TICK_FEVER_EVIDENCE,
    WARD_SKIN_FINDINGS,
    FailedDose,
)
from .test_evidence import (
    ONE_DAY,
    UNREADABLE,
    Attempts,
    JohnesState,
    SampleFact,
    attempts,
    johnes_state,
)
from .test_results import (
    BLOOD_SMEAR_KEY,
    BRUCELLOSIS_DVO_REPORT_KEY,
    BRUCELLOSIS_ISOLATE_KEY,
    BRUCELLOSIS_RETEST_MIN_DAYS,
    CONFIRM_KEY,
    CONFIRMATION_ASK_KEYS,
    DUNG_SAMPLE_KEY,
    FEVER_VET_KEY,
    FINDING_VET_KEY,
    FOOTBATH_KEY,
    HERD_TEST_SAMPLE_KEY,
    JOHNES_REPORT_KEY,
    JOHNES_RETEST_KEY,
    JOHNES_SEGREGATE_KEY,
    JOHNES_SOURCE_GOATS_KEY,
    KID_SCOURS_VET_KEY,
    MANGE_MAX_TREATMENTS,
    MANGE_REPEAT_KEY,
    MANGE_TREATMENT_KEY,
    MANGE_VET_REVIEW_KEY,
    RBPT_KEY,
    RECONFIRM_KEY,
    RECORD_PREGNANCY_OWNER_KEY,
    RESAMPLE_KEY,
    RESCAN_AFTER_DAYS,
    RESCAN_KEY,
    RETEST_KEY,
    SCAN_REVIEW_KEY,
    SEPARATE_MALE_KEY,
    SKIN_REPEAT_KEY,
    SKIN_REPEAT_LATE_KEY,
    SKIN_SCRAPING_KEY,
    SKIN_TREATMENT_KEY,
    SKIN_TREATMENT_REPEAT_DAYS,
    TICK_FEVER_TREATMENT_KEY,
    VET_VISIT_KEY,
    goat_asks,
    handling_days,
    in_brucellosis_cohort,
    in_scan_list,
    task_ask_key,
)

VET_VISIT_DAY = 30
REPEAT = timedelta(days=SKIN_TREATMENT_REPEAT_DAYS)
# A dose up to 13 days before the parasites were seen still counts as her
# first treatment: the next is 14 days after it (IR25).
LOOK_BACK = REPEAT - ONE_DAY
# The shed is dipped together: goats first treated within a week of each other
# are one round, whose repeat waits for the last of them, so nobody's second is
# due later than 21 days after her first ('a second treatment must be made 2 to
# 3 weeks afterward to kill the newly emerging nymphs', Oklahoma State
# University Extension, https://extension.okstate.edu/programs/livestock-entomology/lice;
# 'Treating again 2 weeks after initial treatment is often necessary', MSD,
# https://www.msdvetmanual.com/integumentary-system/lice/lice-in-sheep-and-goats).
# A later first dose is a round of its own (docs/clinical-signoff.md).
ROUND_SPREAD = timedelta(days=7)
# OD-19 part 3: a released Johne's suspect has both tests again 6 months
# after her release.
SUSPECT_RETEST_MONTHS = 6

SKIN_KEYS: frozenset[str] = frozenset({SKIN_TREATMENT_KEY, SKIN_REPEAT_KEY, SKIN_REPEAT_LATE_KEY})
SHED_KEYS: frozenset[str] = frozenset({SKIN_TREATMENT_KEY, SKIN_REPEAT_KEY})
MANGE_KEYS: frozenset[str] = frozenset({MANGE_TREATMENT_KEY, MANGE_REPEAT_KEY})
TREATMENT_KEYS: frozenset[str] = SKIN_KEYS | MANGE_KEYS | {TICK_FEVER_TREATMENT_KEY}
# One goat per duty: its link opens her own record.
ONE_GOAT_KEYS: frozenset[str] = MANGE_KEYS | {TICK_FEVER_TREATMENT_KEY}
CASE_KEYS: frozenset[str] = frozenset({RBPT_KEY, CONFIRM_KEY, RECONFIRM_KEY})
SAMPLE_KEYS: frozenset[str] = CASE_KEYS | {
    SKIN_SCRAPING_KEY,
    BLOOD_SMEAR_KEY,
    RESAMPLE_KEY,
    RESCAN_KEY,
    JOHNES_RETEST_KEY,
    RETEST_KEY,
}
# Duties about one goat, linked to her (never while she is not ACTIVE, IR41).
GOAT_DUTY_KEYS: frozenset[str] = frozenset(
    {
        FEVER_VET_KEY,
        FINDING_VET_KEY,
        KID_SCOURS_VET_KEY,
        MANGE_VET_REVIEW_KEY,
        SCAN_REVIEW_KEY,
        RECORD_PREGNANCY_OWNER_KEY,
        SEPARATE_MALE_KEY,
        BRUCELLOSIS_ISOLATE_KEY,
        JOHNES_SEGREGATE_KEY,
    }
)
# Duties that outlive the goat they are about: her id is in title_args.
FARM_DUTY_KEYS: frozenset[str] = frozenset(
    {BRUCELLOSIS_DVO_REPORT_KEY, JOHNES_REPORT_KEY, JOHNES_SOURCE_GOATS_KEY}
)
OWNED_KEYS: frozenset[str] = (
    TREATMENT_KEYS | SAMPLE_KEYS | GOAT_DUTY_KEYS | FARM_DUTY_KEYS | {FOOTBATH_KEY}
)

# The scan-review problems: the two that only evidence settles (IR39, IR40)
# have no bare Done.
ARRIVAL_LATE_PREGNANT = "ARRIVAL_LATE_PREGNANT"
SCAN_MUCH_EARLIER = "SCAN_MUCH_EARLIER"
OPEN_BUT_RECORDED_PREGNANT = "OPEN_BUT_RECORDED_PREGNANT"
OPEN_BUT_ARRIVAL_LATE_PREGNANT = "OPEN_BUT_ARRIVAL_LATE_PREGNANT"
RECORDS_CONFLICT = "RECORDS_CONFLICT"
EVIDENCE_ONLY_PROBLEMS: frozenset[str] = frozenset({ARRIVAL_LATE_PREGNANT, SCAN_MUCH_EARLIER})


@dataclass(frozen=True)
class Want:
    """One thing one goat still needs (``animal_id`` None: a batch's duty).

    ``due_from`` is the first day the evidence asks it; ``first``: asked on
    that very day even when booked later (the day of the finding); ``on``: the
    handling day a cohort's blood is taken with. ``variant`` keeps two duties
    of one key apart (the tests asked, the round a repeat repeats)."""

    key: str
    animal_id: int | None
    due_from: date
    causes: tuple[str, ...]
    args: Mapping[str, object] = field(default_factory=dict)
    variant: str = ""
    why: str = ""
    first: bool = False
    on: date | None = None
    batch_id: int | None = None


# ---------------------------------------------------------------------------
# Decisions
# ---------------------------------------------------------------------------
def variant_of(key: str, args: Mapping[str, object]) -> str:
    """What keeps two duties of one key apart."""
    if key == RESAMPLE_KEY:
        tests = args.get("tests")
        named = sorted(str(item) for item in tests) if isinstance(tests, list) else []
        return f"{args.get('kind')}:{','.join(named)}"
    if key == JOHNES_RETEST_KEY:
        return "pair" if args.get("with_elisa") else "pcr"
    if key in CASE_KEYS:
        if args.get("confirm"):
            return "confirm"
        return "case" if args.get("investigation_id") else ""
    if key == SKIN_REPEAT_KEY:
        return str(args.get("round") or "")
    if key == SCAN_REVIEW_KEY:
        return str(args.get("problem") or "")
    return ""


def family(key: str, args: Mapping[str, object]) -> str:
    """The duties one decision answers together: the shed's skin treatments;
    a goat's mange course; a sample and its 'sample again'."""
    if key in SKIN_KEYS:
        return "skin"
    if key in MANGE_KEYS:
        return "mange"
    if key in SAMPLE_KEYS:
        asked = sorted(
            f"{ask.kind}:{','.join(sorted(ask.tests or ask.choices))}"
            for ask in goat_asks(key, 0, "", args)
        )
        return f"sample|{';'.join(asked)}"
    return f"{key}|{variant_of(key, args)}"


def _seen_facts(facts: Facts, inspection_id: int, key: str, animal_id: int | None) -> set[str]:
    """What an arrival check (or a day-30 visit) said that a duty of ``key``
    rests on."""
    found = facts.found_on.get(inspection_id, frozenset())
    if key in SKIN_KEYS:
        return {f"find:{goat}:{kind}" for goat, kind in found if kind in WARD_SKIN_FINDINGS}
    if key in (SEPARATE_MALE_KEY, FOOTBATH_KEY):
        check = facts.inspections.get(inspection_id)
        if check is None:
            return set()
        answer = "footbath" if key == FOOTBATH_KEY else f"apart:{animal_id}"
        return {f"{answer}:{check.batch_id}:{check.kind}"}
    if key == FINDING_VET_KEY:
        return {
            f"find:{goat}:{kind}"
            for goat, kind in found
            if goat == animal_id and kind in FINDINGS_NEEDING_CLEARANCE
        }
    if key in (SKIN_SCRAPING_KEY, MANGE_VET_REVIEW_KEY):
        return {f"find:{animal_id}:ITCHY_CRUSTED"}
    row = facts.rows_of.get((inspection_id, animal_id or 0))
    if row is None:
        return set()
    if key == SCAN_REVIEW_KEY:
        return {f"find:{animal_id}:LATE_PREGNANT"}
    seen = row.seen
    if key == FEVER_VET_KEY:
        seen -= {"PALE"}
    elif key == KID_SCOURS_VET_KEY:
        seen &= {"DIARRHOEA"}
    else:  # the blood smear and its re-sample
        seen &= {"PALE", "FEVER"}
    return {f"sign:{animal_id}:{sign}" for sign in seen}


def identities(
    facts: Facts,
    causes: Iterable[str],
    key: str,
    args: Mapping[str, object],
    animal_id: int | None,
    _seen: frozenset[str] = frozenset(),
) -> frozenset[str]:
    """The facts these causes stand for (see the module docstring)."""
    duties = {task.id: task for task in facts.tasks}
    found: set[str] = set()
    for cause in causes:
        if cause in _seen:
            continue
        kind, _, raw = cause.partition(":")
        number = int(raw) if raw.isdigit() else 0
        said = facts.results.get(number) if kind == "result" else None
        if said is not None and said.outcome in UNREADABLE.get(said.test, frozenset()):
            found.add(f"ask:{animal_id}:{family(key, args)}")
        elif said is not None:
            found.add(f"res:{said.sample_id}:{said.test}:{said.outcome}:{said.detail}")
        elif kind == "sample":
            found.add(f"ask:{animal_id}:{family(key, args)}")
        elif kind == "inspection" and number in facts.inspections:
            found |= _seen_facts(facts, number, key, animal_id)
        elif kind == "step" and number in duties:
            found |= identities(
                facts, task_sources(duties[number]), key, args, animal_id, _seen | {cause}
            )
        elif kind in ("case", "johnes"):
            # One case of hers, or one positive sample: a later one is new.
            about = args.get("sample_id") or args.get("investigation_id")
            found.add(f"{cause}:{about}" if about else cause)
        else:
            found.add(cause)
    return frozenset(found)


@dataclass(frozen=True)
class LeftOut:
    """One goat left out of a treatment duty with a reason, for good or put off
    to a day (``again_on``). ``counts_from``: the first day a dose is that
    treatment."""

    task_id: int
    key: str
    on: date | None
    again_on: date | None
    facts: frozenset[str]
    tag: str = ""
    reason: str = ""
    counts_from: date | None = None

    def overtaken(self, dosed: date) -> bool:
        """A dose of that day says otherwise: one given after the word, or on its
        very day when it is the treatment she was left out of. The one before it
        is not: she may be left out of the repeat on the day she had her first
        (repair 7)."""
        if self.on is None or dosed != self.on:
            return self.on is None or dosed > self.on
        return dosed >= (self.counts_from or date.min)


def counts_from_of(key: str, args: Mapping[str, object], animal_id: int) -> date | None:
    """The first day a dose of hers counts for a treatment duty."""
    own = args.get("counts_from")
    if isinstance(own, dict) and (day := iso(own.get(str(animal_id)))) is not None:
        return day
    after = iso(args.get("treated_after"))
    if after is not None and key in (MANGE_REPEAT_KEY, SKIN_REPEAT_KEY, SKIN_REPEAT_LATE_KEY):
        return after + REPEAT
    return iso(args.get("treat_from"))


def last_word(entries: Iterable[LeftOut]) -> LeftOut | None:
    """The last of these decisions: it stands instead of the ones before it (a
    goat put off to a day may be left out on it, or put off to another)."""
    return max(entries, key=lambda entry: (entry.on or date.min, entry.task_id), default=None)


@dataclass
class Decisions:
    """What people answered, by the facts they answered."""

    facts: Facts
    answered: dict[tuple[str, int | None], set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )
    left_out: dict[tuple[str, int], list[LeftOut]] = field(
        default_factory=lambda: defaultdict(list)
    )

    def of(self, want: Want) -> frozenset[str]:
        """The facts already answered for her, of the want's family."""
        fam = family(want.key, want.args)
        shed = self.answered.get((fam, None), set())
        return frozenset(shed | self.answered.get((fam, want.animal_id), set()))

    def stands(self, want: Want) -> bool:
        """Whether the want is still asked: a fact of it nobody answered."""
        asked = identities(self.facts, want.causes, want.key, want.args, want.animal_id)
        return not asked or not asked <= self.of(want)


def iso(value: object) -> date | None:
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def answered_by_person(task: Task, key: str) -> bool:
    """A person closed it in a way that answers its facts: a skip with a
    reason; the Done of a duty that asks for a look or a report (a sample or
    a treatment is answered by its own record, never by a tap). A close by the
    system itself (``closure``) decides nothing."""
    if task.status == TaskStatus.SKIPPED.value:
        return task.skipped_by_id is not None
    if task.status not in (TaskStatus.DONE.value, TaskStatus.VERIFIED.value):
        return False
    if key in TREATMENT_KEYS or key in SAMPLE_KEYS:
        return False
    args = task.title_args or {}
    if key == SCAN_REVIEW_KEY and args.get("problem") in EVIDENCE_ONLY_PROBLEMS:
        return False
    return task.completed_by_id is not None or "closure" not in args


def read_decisions(facts: Facts) -> Decisions:
    """Every decision the finished and open duties carry."""
    found = Decisions(facts)
    for task in facts.tasks:
        key = task_ask_key(task) or ""
        args = task.title_args or {}
        if key not in OWNED_KEYS:
            continue
        fam = family(key, args)
        causes = task_sources(task)
        if answered_by_person(task, key):
            goats: Sequence[int | None] = named_goats(task) or [None]
            if key in SHED_KEYS or key == FOOTBATH_KEY:
                # A skip of the shed's own step answers for the whole shed,
                # goats that come later included.
                goats = [None]
            for goat in goats:
                found.answered[(fam, goat)] |= identities(facts, causes, key, args, goat)
        for item in args.get("left_out") or []:
            if not isinstance(item, dict) or not isinstance(item.get("animal_id"), int):
                continue
            goat_id = int(item["animal_id"])
            kept = item.get("causes")
            entry = LeftOut(
                task.id,
                key,
                iso(item.get("on")),
                iso(item.get("again_on")),
                identities(facts, kept if isinstance(kept, list) else causes, key, args, goat_id),
                str(item.get("tag") or ""),
                str(item.get("reason") or ""),
                counts_from_of(key, args, goat_id),
            )
            found.left_out[(fam, goat_id)].append(entry)
            if key in SKIN_KEYS or entry.again_on is not None:
                continue
            if key not in MANGE_KEYS or not _injected_since(facts, goat_id, entry):
                # Mange and tick fever: the owner's leave-out ends the ask until
                # a new positive result. Injected all the same, she has begun her
                # course: one injection alone leaves the eggs, so it goes on.
                found.answered[(fam, goat_id)] |= entry.facts
    return found


def _injected_since(facts: Facts, animal_id: int, said: LeftOut) -> bool:
    return said.on is not None and any(
        dose.route_class == "INJECTION" and said.overtaken(dose.day)
        for dose in facts.ivermectin.get(animal_id, ())
    )


# ---------------------------------------------------------------------------
# One ask and its attempts
# ---------------------------------------------------------------------------
def _since_arrival(facts: Facts, animal_id: int) -> date:
    goat = facts.animals[animal_id]
    return goat.purchase_date or goat.date_of_birth or date.min


def sample_again(
    kind: str,
    test: str,
    animal_id: int,
    tried: Attempts,
    *causes: str,
    not_before: date | None = None,
    optional: Sequence[str] = (),
) -> Want:
    """'Sample again': the ask the last attempt left unanswered."""
    args: dict[str, object] = {"kind": kind, "tests": [test]}
    if optional:
        args["optional"] = list(optional)
    if not_before is not None:
        args["not_before"] = not_before.isoformat()
    return Want(
        RESAMPLE_KEY,
        animal_id,
        tried.due or date.min,
        (tried.cause, *causes),
        args,
        variant_of(RESAMPLE_KEY, args),
        tried.why,
    )


# ---------------------------------------------------------------------------
# Tick fever and mange
# ---------------------------------------------------------------------------
def tick_fever_wants(facts: Facts, animal_id: int, decided: Decisions) -> list[Want]:
    """R61: the smear her fever or paleness asks (unless one was taken since
    her purchase), then the treatment of her latest positive one, unless a
    drug for its organism was given since: on or after the smear, or for her
    first positive on or after the check that saw the signs (treated on
    sight). Put off to a day, it is asked on that day."""
    if not facts.in_shed(animal_id):
        return []
    rows = facts.rows(animal_id)
    row = facts.arrivals.get(animal_id)
    found: list[Want] = []
    shown = row is not None and (row.fever or row.pale)
    if shown and row is not None:
        cause = f"inspection:{row.inspection_id}"
        tried = attempts(rows, BLOOD_SMEAR, (TEST_BLOOD_SMEAR,), _since_arrival(facts, animal_id))
        if tried.state == "NEVER":
            found.append(Want(BLOOD_SMEAR_KEY, animal_id, row.on, (cause,), first=True))
        elif tried.state == "AGAIN":
            found.append(sample_again(BLOOD_SMEAR, TEST_BLOOD_SMEAR, animal_id, tried, cause))
    positives = [
        sample
        for sample in sorted(rows, key=lambda item: item.order)
        if sample.live and sample.outcome(TEST_BLOOD_SMEAR) == POSITIVE
    ]
    if not positives:
        return found
    smear = positives[-1]
    reading = smear.readings[TEST_BLOOD_SMEAR]
    drugs = ORGANISM_DRUGS.get(reading.organism or "", frozenset(TICK_FEVER_EVIDENCE))
    start = smear.on
    if shown and row is not None and len(positives) == 1:
        start = min(start, row.on)
    treated = any(
        dose.day >= start and dose.substances & drugs
        for dose in facts.tick_fever.get(animal_id, ())
    )
    declined = any(
        dose.day >= start and dose.substances & drugs for dose in facts.declined.get(animal_id, ())
    )
    if not treated and not declined:
        args: dict[str, object] = {"treat_from": start.isoformat()}
        if reading.organism:
            args["organism"] = reading.organism
        cause = f"result:{reading.result_id}"
        want = Want(TICK_FEVER_TREATMENT_KEY, animal_id, reading.on, (cause,), args)
        found.append(_postponed(want, decided))
    return found


def counted(days: Iterable[date], start: date) -> list[date]:
    """The treatment days that count from ``start``: each at least 14 days
    after the one counted before it."""
    kept: list[date] = []
    for day in sorted(set(days)):
        if day >= start and (not kept or day >= kept[-1] + REPEAT):
            kept.append(day)
    return kept


@dataclass(frozen=True)
class MangeCourse:
    """A goat's mange course: her first live positive scraping, and every
    ivermectin injection from 13 days before it (one given on sight is the
    first treatment)."""

    first: SampleFact
    injections: tuple[date, ...]
    given: tuple[date, ...]

    @property
    def cause(self) -> str:
        return f"result:{self.first.readings[TEST_SKIN_SCRAPING].result_id}"


def mange_course(facts: Facts, animal_id: int) -> MangeCourse | None:
    first = next(
        (
            row
            for row in sorted(facts.rows(animal_id), key=lambda item: item.order)
            if row.live and row.outcome(TEST_SKIN_SCRAPING) == POSITIVE
        ),
        None,
    )
    if first is None:
        return None
    start = first.on - LOOK_BACK
    injections = sorted(
        {
            dose.day
            for dose in facts.ivermectin.get(animal_id, ())
            if dose.route_class == "INJECTION" and dose.day >= start
        }
    )
    return MangeCourse(first, tuple(injections), tuple(counted(injections, start)))


def mange_wants(facts: Facts, animal_id: int, decided: Decisions) -> list[Want]:
    """R59: the scraping her itchy skin asks; after a positive one two
    injections 14 days apart, then a re-scraping 14 days after the last; if it
    is still positive another, up to four, then the vet's review. No live
    positive scraping: no course."""
    if not facts.in_shed(animal_id):
        return []
    rows = facts.rows(animal_id)
    course = mange_course(facts, animal_id)
    if course is None:
        itchy = next(
            (
                item
                for item in facts.findings
                if item.animal_id == animal_id
                and item.kind == "ITCHY_CRUSTED"
                and item.cleared_on is None
            ),
            None,
        )
        if itchy is None:
            return []
        cause = f"inspection:{itchy.inspection_id}"
        tried = attempts(
            rows, SKIN_SCRAPING, (TEST_SKIN_SCRAPING,), _since_arrival(facts, animal_id)
        )
        if tried.state == "NEVER":
            return [Want(SKIN_SCRAPING_KEY, animal_id, itchy.found_on, (cause,), first=True)]
        if tried.state == "AGAIN":
            return [sample_again(SKIN_SCRAPING, TEST_SKIN_SCRAPING, animal_id, tried, cause)]
        return []
    newest = max(row.on for row in rows if row.live and row.outcome(TEST_SKIN_SCRAPING) == POSITIVE)
    if any(
        "ivermectin" in dose.substances and dose.day >= newest
        for dose in facts.declined.get(animal_id, ())
    ):
        # Voided with 'do not ask for it again': over until a new positive.
        return []
    given = course.given
    base: dict[str, object] = {
        "treat_from": min([course.first.on, *given[:1]]).isoformat(),
        "treatment": len(given) + 1,
    }
    if not given:
        want = Want(
            MANGE_TREATMENT_KEY,
            animal_id,
            course.first.readings[TEST_SKIN_SCRAPING].on,
            (course.cause,),
            base,
        )
        return [_postponed(want, decided)]
    floor = course.injections[-1] + REPEAT
    repeat = {**base, "treated_after": given[-1].isoformat()}
    if len(given) == 1:
        return [
            _postponed(Want(MANGE_REPEAT_KEY, animal_id, floor, (course.cause,), repeat), decided)
        ]
    tried = attempts(rows, SKIN_SCRAPING, (TEST_SKIN_SCRAPING,), given[-1] + ONE_DAY)
    if tried.reads:
        last = tried.reads[-1].readings[TEST_SKIN_SCRAPING]
        if last.outcome == NEGATIVE:
            return []
        cause = f"result:{last.result_id}"
        if len(given) >= MANGE_MAX_TREATMENTS:
            return [Want(MANGE_VET_REVIEW_KEY, animal_id, last.on, (cause,), {"count": len(given)})]
        return [
            _postponed(
                Want(MANGE_REPEAT_KEY, animal_id, max(floor, last.on), (cause,), repeat), decided
            )
        ]
    if tried.waiting:
        return []
    return [
        Want(
            SKIN_SCRAPING_KEY,
            animal_id,
            max(floor, tried.due or floor),
            (course.cause,),
            {"recheck": True, "not_before": floor.isoformat()},
        )
    ]


def _postponed(want: Want, decided: Decisions) -> Want:
    """Left out 'today' with a day to ask her again: asked on that day (the last
    one given)."""
    entries = decided.left_out.get((family(want.key, want.args), want.animal_id or 0), [])
    said = last_word(entries)
    if said is None or said.again_on is None:
        return want
    return replace(want, due_from=max(want.due_from, said.again_on))


# ---------------------------------------------------------------------------
# Johne's (OD-19)
# ---------------------------------------------------------------------------
def _pool_answer(rows: Iterable[SampleFact]) -> SampleFact | None:
    """The last Johne's pool that named her."""
    pools = [row for row in rows if not row.own and row.kind == JOHNES_FAECES and not row.no_sample]
    return max(pools, key=lambda row: row.order) if pools else None


def johnes_wants(facts: Facts, animal_id: int) -> list[Want]:
    """OD-19 parts 2 and 3: her own PCR after an owner's pool that gave no
    clean answer; her own PCR after a positive ELISA with none read; both
    tests again after a positive ELISA with a negative PCR; and both, 6 months
    after her release, for a suspect. The day-1 and day-30 asks that failed
    are asked again."""
    if not facts.active(animal_id):
        return []
    rows = facts.rows(animal_id)
    state = johnes_state(rows)
    if state.positive is not None or state.reactor is not None:
        return []
    pool = _pool_answer(rows)
    own_read = any(
        row.own and row.live and row.outcome(TEST_JOHNES_PCR) == NEGATIVE for row in rows
    )
    pool_negative = pool is not None and pool.outcome(TEST_JOHNES_PCR) == NEGATIVE
    if state.asking is not None:
        return _after_a_positive_elisa(
            animal_id, rows, state.asking, own_read or pool_negative, facts
        )
    wants: list[Want] = []
    if pool is not None:
        wants = _after_a_pool(facts, animal_id, rows, pool)
    if not wants:
        wants = _johnes_again(facts, animal_id, rows, pool)
    return wants or _suspect_retest(facts, animal_id, rows, state)


def _after_a_positive_elisa(
    animal_id: int, rows: Sequence[SampleFact], asking: SampleFact, pcr_read: bool, facts: Facts
) -> list[Want]:
    reading = asking.readings[TEST_JOHNES_ELISA]
    cause = f"result:{reading.result_id}"
    later = [row for row in rows if row.order > asking.order]
    if not pcr_read:
        # Only a PCR confirms: hers first, from the stored sample when the
        # day-1 dung was kept frozen; one on its way (the owner's pool that
        # names her included) is waited for.
        unread = [
            row
            for row in rows
            if row.live
            and row.kind == JOHNES_FAECES
            and not row.no_sample
            and TEST_JOHNES_PCR not in row.readings
        ]
        if any(not row.frozen for row in unread):
            return []
        waiting = [row for row in unread if row.own]
        tried = attempts(
            [row for row in rows if row not in waiting],
            JOHNES_FAECES,
            (TEST_JOHNES_PCR,),
            _since_arrival(facts, animal_id),
        )
        stored = {"from_stored": True} if waiting else {}
        due = max(reading.on, tried.due) if tried.due is not None else reading.on
        if waiting:
            due = reading.on
        return [Want(JOHNES_RETEST_KEY, animal_id, due, (cause,), stored, "pcr", "ELISA_POSITIVE")]
    dung = attempts(later, JOHNES_FAECES, (TEST_JOHNES_PCR,), date.min)
    blood = attempts(later, SERUM, (TEST_JOHNES_ELISA,), date.min)
    if dung.state == "ANSWERED" and blood.state == "ANSWERED":
        return []
    if "ANSWERED" in (dung.state, blood.state) and "AGAIN" in (dung.state, blood.state):
        # One of the pair is in; only the other is taken again.
        kind, test, tried = (
            (SERUM, TEST_JOHNES_ELISA, blood)
            if blood.state == "AGAIN"
            else (JOHNES_FAECES, TEST_JOHNES_PCR, dung)
        )
        return [sample_again(kind, test, animal_id, tried, cause)]
    due = max([reading.on, *(item.due for item in (dung, blood) if item.due is not None)])
    return [
        Want(
            JOHNES_RETEST_KEY,
            animal_id,
            due,
            (cause,),
            {"with_elisa": True},
            "pair",
            "ELISA_POSITIVE_PCR_NEGATIVE",
        )
    ]


def _after_a_pool(
    facts: Facts, animal_id: int, rows: Sequence[SampleFact], pool: SampleFact
) -> list[Want]:
    """OD-19 part 2: a positive, unreadable or voided pool asks each member's
    own stored sample."""
    if pool.live and (
        TEST_JOHNES_PCR not in pool.readings or pool.outcome(TEST_JOHNES_PCR) == NEGATIVE
    ):
        return []
    since = [row for row in rows if row.order > pool.order]
    tried = attempts(since, JOHNES_FAECES, (TEST_JOHNES_PCR,), date.min)
    if tried.state == "ANSWERED":
        return []
    if pool.live:
        reading = pool.readings[TEST_JOHNES_PCR]
        cause, due = f"result:{reading.result_id}", reading.on
        why = "POOL_POSITIVE" if reading.outcome == POSITIVE else "POOL_UNREADABLE"
    else:
        cause, due, why = f"sample:{pool.id}", pool.on, "POOL_VOIDED"
    if tried.due is not None:
        due = max(due, tried.due)
    del facts
    return [Want(JOHNES_RETEST_KEY, animal_id, due, (cause,), {"from_stored": True}, "pcr", why)]


def _johnes_again(
    facts: Facts, animal_id: int, rows: Sequence[SampleFact], pool: SampleFact | None
) -> list[Want]:
    """Her own day-1 dung, or the ELISA of a serum, that gave no answer.
    Asked while she is in the cohort by the age now on record."""
    batch = facts.batch_of(animal_id)
    goat = facts.animals[animal_id]
    if batch is None or not in_brucellosis_cohort(goat, batch, facts.day):
        return []
    found: list[Want] = []
    if pool is None or pool.voided:
        dung = attempts(rows, JOHNES_FAECES, (TEST_JOHNES_PCR,), batch.date)
        if dung.state == "AGAIN":
            found.append(
                sample_again(JOHNES_FAECES, TEST_JOHNES_PCR, animal_id, dung, not_before=batch.date)
            )
    # The ELISA is the farm's choice on a serum: a voided tube asks nothing.
    bled = [row for row in rows if not row.voided]
    blood = attempts(bled, SERUM, (TEST_JOHNES_ELISA,), batch.date)
    if blood.state == "AGAIN" and blood.why != "MISSED":
        found.append(sample_again(SERUM, TEST_JOHNES_ELISA, animal_id, blood))
    return found


def _suspect_retest(
    facts: Facts, animal_id: int, rows: Sequence[SampleFact], state: JohnesState
) -> list[Want]:
    if not state.suspect or facts.in_shed(animal_id):
        return []
    left = [stay.end for stay in facts.stays.get(animal_id, ()) if stay.end is not None]
    if not left or state.cleared is None:
        return []
    floor = add_months(max(max(left), state.cleared), SUSPECT_RETEST_MONTHS)
    if facts.day < floor:
        # Asked on that day, never before: an asked retest holds her sale.
        return []
    since = [row for row in rows if row.on >= floor]
    dung = attempts(since, JOHNES_FAECES, (TEST_JOHNES_PCR,), date.min)
    blood = attempts(since, SERUM, (TEST_JOHNES_ELISA,), date.min)
    if dung.state == "ANSWERED" and blood.state == "ANSWERED":
        return []
    due = max([floor, *(item.due for item in (dung, blood) if item.due is not None)])
    return [
        Want(
            JOHNES_RETEST_KEY,
            animal_id,
            due,
            (f"suspect:{animal_id}",),
            {"with_elisa": True, "not_before": floor.isoformat()},
            "pair",
            "SUSPECT_SIX_MONTHS",
        )
    ]


# ---------------------------------------------------------------------------
# Pregnancy scans
# ---------------------------------------------------------------------------
def scan_wants(facts: Facts, animal_id: int) -> list[Want]:
    """R20 (5): a scan that was missed, voided or not sure is taken again,
    until a kidding, a loss or a pregnancy recorded since answers it, she
    leaves the scan list, or no goat could still be carrying."""
    goat = facts.animals[animal_id]
    if not facts.active(animal_id) or goat.sex != "F":
        return []
    rows = [row for row in facts.rows(animal_id) if row.kind == PREGNANCY_SCAN]
    if not rows:
        return []
    ends = facts.pregnancy_ends(animal_id)
    recorded = facts.open_pregnancy(animal_id)
    settled = [*ends, *([recorded.confirmed_on] if recorded and recorded.confirmed_on else [])]

    def moot(since: date) -> bool:
        return (
            any(day >= since for day in settled)
            or not in_scan_list(goat, since)
            or facts.day > since + timedelta(days=GOAT_PROFILE.max_gestation_days)
        )

    read = [
        row
        for row in sorted(rows, key=lambda item: item.order)
        if row.live and row.outcome(TEST_PREGNANCY_SCAN) not in (None, SAMPLE_FAILED)
    ]
    if read:
        last = read[-1]
        if last.outcome(TEST_PREGNANCY_SCAN) != NOT_SURE or moot(last.on):
            return []
        floor = last.on + timedelta(days=RESCAN_AFTER_DAYS)
        later = attempts(
            [row for row in rows if row.order > last.order],
            PREGNANCY_SCAN,
            (TEST_PREGNANCY_SCAN,),
            date.min,
        )
        if later.waiting:
            return []
        return [
            Want(
                RESCAN_KEY,
                animal_id,
                max([floor, *([later.due] if later.due is not None else [])]),
                (f"result:{last.readings[TEST_PREGNANCY_SCAN].result_id}",),
                {"not_before": floor.isoformat()},
                why="NOT_SURE",
            )
        ]
    tried = attempts(rows, PREGNANCY_SCAN, (TEST_PREGNANCY_SCAN,), date.min)
    first = min(rows, key=lambda row: row.order).on
    if tried.state != "AGAIN" or tried.due is None or moot(first):
        return []
    return [
        Want(
            RESCAN_KEY,
            animal_id,
            tried.due,
            (tried.cause,),
            {"missed": True, "not_before": first.isoformat()},
            why="MISSED",
        )
    ]


# ---------------------------------------------------------------------------
# Brucellosis
# ---------------------------------------------------------------------------
def _closed_or_open_case(facts: Facts, animal_id: int) -> bool:
    """She is confirmed positive, or her own case is open."""
    return any(
        case.status in (INVESTIGATION_OPEN, CLOSED_POSITIVE)
        for case in facts.cases.get(animal_id, ())
    )


def retest_wants(facts: Facts) -> list[Want]:
    """R40 (4), R42 (IR29): every active goat of the cohort that shared the
    shed with a confirmed positive, or with a goat that left the herd with her
    case open, is bled again 30 or more days after the last day the two shared
    it, wherever she is now and whatever day either was bought. An RBPT, or a
    confirmed-negative serum, on or after that day answers it. A kid born in the
    shed, or a herd goat isolated there, too young that day (or no breeding male
    yet) is bled once it joins the cohort: no purchase asks its first test, and
    it may not be bred before it (services/exits). A goat with her own case, or
    confirmed positive, is left out."""
    need: dict[int, tuple[date, list[str], str]] = {}
    for reactor_id, cases in sorted(facts.cases.items()):
        reactor = facts.animals.get(reactor_id)
        if reactor is None or not any(
            case.status in (CLOSED_POSITIVE, LEFT_HERD) for case in cases
        ):
            continue
        for animal_id in sorted(facts.read):
            goat = facts.animals[animal_id]
            if (
                animal_id == reactor_id
                or goat.status != AnimalStatus.ACTIVE.value
                or _closed_or_open_case(facts, animal_id)
            ):
                continue
            together, last = last_shared_day(
                facts.stays.get(animal_id, ()), facts.stays.get(reactor_id, ())
            )
            if together or last is None:
                continue
            floor = last + timedelta(days=BRUCELLOSIS_RETEST_MIN_DAYS)
            batch = facts.batch_of(animal_id)
            if not in_brucellosis_cohort(goat, batch, floor):
                if batch is not None or not in_brucellosis_cohort(goat, None, facts.day):
                    # A bought one is asked her own first test at 6 months.
                    continue
                floor = max(floor, _six_months_on(facts, animal_id) or floor)
            known = need.get(animal_id)
            causes = [*(known[1] if known else []), f"case-retest:{reactor_id}"]
            tag = reactor.tag_number[:50]
            if known is not None and known[0] >= floor:
                floor, tag = known[0], known[2]
            need[animal_id] = (floor, causes, tag)
    found: list[Want] = []
    for animal_id, (floor, causes, tag) in sorted(need.items()):
        rows = facts.rows(animal_id)
        tried = attempts(rows, SERUM, (TEST_RBPT,), floor)
        cleared = any(row.live and row.on >= floor and row.confirmed_negative for row in rows)
        if tried.state == "ANSWERED" or cleared:
            continue
        found.append(
            Want(
                RETEST_KEY,
                animal_id,
                max([floor, *([tried.due] if tried.due is not None else [])]),
                tuple(causes),
                {"reactor_tag": tag, "not_before": floor.isoformat()},
                why="COHORT_RETEST",
            )
        )
    return found


def case_wants(facts: Facts, animal_id: int, episodes: Sequence[Episode]) -> list[Want]:
    """R40, R43: the open case's one next sample, its keep-apart duty and,
    once the lab confirmed her, the written report (IR19: once per positive
    sample)."""
    cases = facts.cases.get(animal_id, ())
    row = next((case for case in cases if case.status == INVESTIGATION_OPEN), None)
    source = f"case:{animal_id}"
    goat = facts.animals[animal_id]
    tag = goat.tag_number[:50]
    found: list[Want] = []
    episode = next((item for item in episodes if item.is_open), None)
    if row is not None and episode is not None and facts.active(animal_id):
        ask = next_ask(episode, date.min)
        if ask is not None:
            tests: Collection[str] = (
                CONFIRMATION_TESTS if ask.key in CONFIRMATION_ASK_KEYS else (TEST_RBPT,)
            )
            if ask.confirm:
                # Both tests on one serum. His blood of that day still at the
                # laboratory, whatever it was sent for, is waited for: read
                # negative on the RBPT alone, it asks the confirmation (next_ask).
                tests = (TEST_RBPT, *CONFIRMATION_TESTS)
            tried = attempts(facts.rows(animal_id), SERUM, tests, ask.not_before)
            args: dict[str, object] = {
                "investigation_id": row.id,
                "not_before": ask.not_before.isoformat(),
            }
            if ask.confirm:
                args["confirm"] = True
            if tried.state != "ANSWERED":
                found.append(
                    Want(
                        ask.key,
                        animal_id,
                        max([ask.not_before, *([tried.due] if tried.due is not None else [])]),
                        (source,),
                        args,
                        variant_of(ask.key, args),
                    )
                )
        if not _finished_for(facts, BRUCELLOSIS_ISOLATE_KEY, "investigation_id", row.id):
            found.append(
                Want(
                    BRUCELLOSIS_ISOLATE_KEY,
                    animal_id,
                    episode.start,
                    (source,),
                    {"tag": tag, "investigation_id": row.id, "suspect": not episode.reactor},
                )
            )
    positive = next((item for item in episodes if item.status == CLOSED_POSITIVE), None)
    if positive is not None and positive.closed_by_result_id is not None:
        said = facts.results.get(positive.closed_by_result_id)
        sample_id = said.sample_id if said is not None else 0
        read_on = _read_on(facts, animal_id, positive.closed_by_result_id) or positive.start
        closed = next((case for case in cases if case.status == CLOSED_POSITIVE), None)
        if (
            row is None
            and closed is not None
            and facts.active(animal_id)
            and not _finished_for(facts, BRUCELLOSIS_ISOLATE_KEY, "investigation_id", closed.id)
        ):
            # Confirmed before the crew penned her apart: that stands.
            found.append(
                Want(
                    BRUCELLOSIS_ISOLATE_KEY,
                    animal_id,
                    positive.start,
                    (source,),
                    {"tag": tag, "investigation_id": closed.id, "suspect": not positive.reactor},
                )
            )
        if _still_reported(
            facts, BRUCELLOSIS_DVO_REPORT_KEY, animal_id, read_on
        ) and not _finished_for(facts, BRUCELLOSIS_DVO_REPORT_KEY, "sample_id", sample_id):
            found.append(
                Want(
                    BRUCELLOSIS_DVO_REPORT_KEY,
                    animal_id,
                    read_on,
                    (source,),
                    {"tag": tag, "sample_id": sample_id, "dedupe": f"animal:{animal_id}"},
                )
            )
    return found


def _read_on(facts: Facts, animal_id: int, result_id: int) -> date | None:
    for row in facts.rows(animal_id):
        for reading in row.readings.values():
            if reading.result_id == result_id:
                return reading.on
    return None


def _still_reported(facts: Facts, key: str, animal_id: int, read_on: date) -> bool:
    """Whether a report about her can still be asked. One of a goat that left is
    asked for as long as the finished duties are kept: later its own Done is gone
    and would be asked again. A report still open stays until it is sent."""
    return (
        facts.active(animal_id)
        or read_on >= facts.day - timedelta(days=HORIZON_DAYS)
        or any(task.title_key == key and animal_id in named_goats(task) for task in facts.pending)
    )


def _finished_for(facts: Facts, key: str, name: str, value: int) -> bool:
    """A person finished (or skipped) the duty made for exactly that fact."""
    return any(
        task.title_key == key
        and (task.title_args or {}).get(name) == value
        and answered_by_person(task, key)
        for task in facts.finished
    )


def cohort_wants(facts: Facts, animal_id: int, owed: Collection[int]) -> list[Want]:
    """R39, R44 (IR42): a blood test for every goat that joined the breeding
    cohort without one. In the shed, on the next handling day from day 30: a
    doeling that turned 6 months after the visit, a male kept for breeding.
    In the herd: a bought female of 6 months or more, or a male kept for
    breeding, with no negative since the purchase; a doe from 30 days after a
    kidding or loss. A male kept for breeding after day 1 gives the Johne's
    dung sample he was never asked while he is in the shed ('the buck is tested
    in quarantine in any case', OD-19). A breeding bar of any kind ends it."""
    goat = facts.animals[animal_id]
    batch = facts.batch_of(animal_id)
    if (
        batch is None
        or not facts.active(animal_id)
        or animal_id in owed
        or _closed_or_open_case(facts, animal_id)
    ):
        return []
    rows = facts.rows(animal_id)
    barred = bool(facts.bars.get(animal_id))
    kept = goat.sex == "M" and bool(goat.retain_as_sire)
    found: list[Want] = []
    if facts.in_shed(animal_id):
        if kept and not barred and in_brucellosis_cohort(goat, batch, facts.day):
            found.extend(_first_dung(facts, animal_id, rows))
        day30 = quarantine_step_due(batch, VET_VISIT_DAY)
        tried = attempts(rows, SERUM, (TEST_RBPT,), day30)
        if tried.state == "AGAIN" and in_brucellosis_cohort(goat, batch, facts.day):
            found.append(
                sample_again(
                    SERUM,
                    TEST_RBPT,
                    animal_id,
                    tried,
                    not_before=day30,
                    optional=(TEST_JOHNES_ELISA,),
                )
            )
        if tried.state != "NEVER" or barred or batch.id in facts.open_visits:
            return found
        if not in_brucellosis_cohort(goat, batch, max(facts.day, day30)):
            return found
        if batch.id in facts.visits and (
            facts.day < day30 or (in_brucellosis_cohort(goat, batch, day30) and not kept)
        ):
            # The day-30 visit asked her (round C holds one it missed).
            return found
        floor = max(facts.day, day30)
        found.append(
            Want(
                RBPT_KEY,
                animal_id,
                day30,
                ("cadence",),
                {"cohort": True, "not_before": day30.isoformat()},
                on=next((day for day in handling_days(batch) if day >= floor), floor),
            )
        )
        return found
    if (
        barred
        or not (goat.sex == "F" or kept)
        or animal_id in facts.tested_negative
        or not in_brucellosis_cohort(goat, batch, facts.day)
    ):
        return found
    since = goat.purchase_date or batch.date
    tried = attempts(rows, SERUM, (TEST_RBPT,), since)
    if tried.waiting:
        return found
    if tried.state == "AGAIN" and tried.why == "UNREADABLE":
        # The laboratory could not read her blood: asked again as such (she
        # waits for it, services/exits).
        found.append(sample_again(SERUM, TEST_RBPT, animal_id, tried))
        return found
    turned = _six_months_on(facts, animal_id) or since
    left = [stay.end for stay in facts.stays.get(animal_id, ()) if stay.end is not None]
    after = [
        day for day in (_since_her_young(facts, animal_id), _mated_from(facts, animal_id)) if day
    ]
    found.append(
        Want(
            RBPT_KEY,
            animal_id,
            max([since, turned, *left, *after, *([tried.due] if tried.due is not None else [])]),
            (f"retain:{animal_id}",),
            {},
            why="KEPT_FOR_BREEDING" if goat.sex == "M" else "BEFORE_BREEDING",
        )
    )
    return found


def _since_her_young(facts: Facts, animal_id: int) -> date | None:
    """30 days after her last kidding or loss: no test is sure before it (WOAH
    Terrestrial Code 8.4)."""
    ended = [day for day in facts.pregnancy_ends(animal_id) if day <= facts.day]
    return max(ended) + timedelta(days=BRUCELLOSIS_RETEST_MIN_DAYS) if ended else None


def _mated_from(facts: Facts, animal_id: int) -> date | None:
    """The first day a mating with an untested bought goat asks her test: the
    male's at once, the doe's 30 days after it."""
    served = facts.mated.get(animal_id)
    if served is None or facts.animals[animal_id].sex != "F":
        return served
    return served + timedelta(days=BRUCELLOSIS_RETEST_MIN_DAYS)


def mating_wants(
    facts: Facts, animal_id: int, owed: Collection[int], others: Sequence[Want]
) -> list[Want]:
    """A mating nobody chose, with a bought goat that has had no negative
    brucellosis test (the owner's record, api/breeding): each of the two with
    none is tested in the herd, whatever her age and wherever she was born,
    unless ``others`` already ask it."""
    floor = _mated_from(facts, animal_id)
    if (
        floor is None
        or facts.in_shed(animal_id)
        or animal_id in facts.tested_negative
        or animal_id in owed
        or _closed_or_open_case(facts, animal_id)
        or any(TEST_RBPT in _tests_of(want) for want in others if want.key in SAMPLE_KEYS)
    ):
        return []
    tried = attempts(facts.rows(animal_id), SERUM, (TEST_RBPT,), floor)
    if tried.state == "ANSWERED":
        return []
    fresh = _since_her_young(facts, animal_id)
    days = [floor, *(day for day in (fresh, tried.due) if day is not None)]
    cause = f"mating:{animal_id}"
    return [Want(RBPT_KEY, animal_id, max(days), (cause,), {}, why="AFTER_A_MATING")]


def _six_months_on(facts: Facts, animal_id: int) -> date | None:
    from .test_results import BRUCELLOSIS_TEST_MIN_AGE_MONTHS

    dob = quarantine_dob(facts.animals[animal_id])
    return add_months(dob, BRUCELLOSIS_TEST_MIN_AGE_MONTHS) if dob is not None else None


def _first_dung(facts: Facts, animal_id: int, rows: Sequence[SampleFact]) -> list[Want]:
    """A buck kept after day 1 was never asked the Johne's dung PCR."""
    batch = facts.batch_of(animal_id)
    if batch is None or any(row.kind == JOHNES_FAECES for row in rows):
        return []
    args: dict[str, object] = {
        "kind": JOHNES_FAECES,
        "tests": [TEST_JOHNES_PCR],
        "first_sample": True,
    }
    return [
        Want(
            RESAMPLE_KEY,
            animal_id,
            batch.date,
            (f"retain:{animal_id}",),
            args,
            variant_of(RESAMPLE_KEY, args),
            "KEPT_FOR_BREEDING",
        )
    ]


# ---------------------------------------------------------------------------
# What the arrival check asks of the vet and the crew
# ---------------------------------------------------------------------------
def look_wants(facts: Facts, animal_id: int, others: Sequence[Want]) -> list[Want]:
    """R46, R62, R4: the fever visit, the scouring kid, and the vet's look at
    each finding that waits for her clearance (an itchy one once no scraping
    or mange treatment of hers is still open)."""
    if not facts.in_shed(animal_id):
        return []
    found: list[Want] = []
    row = facts.arrivals.get(animal_id)
    if row is not None:
        cause = (f"inspection:{row.inspection_id}",)
        if row.fever:
            found.append(
                Want(
                    FEVER_VET_KEY,
                    animal_id,
                    row.on,
                    cause,
                    {
                        "temperature": row.temperature,
                        "signs": list(row.told_signs),
                        "batch_id": row.batch_id,
                    },
                    first=True,
                )
            )
        found.extend(_scours_wants(facts, animal_id))
    waiting = [
        item
        for item in facts.findings
        if item.animal_id == animal_id
        and item.cleared_on is None
        and item.kind in FINDINGS_NEEDING_CLEARANCE
    ]
    at_the_lab = any(
        sample.live
        and not sample.no_sample
        and sample.kind == SKIN_SCRAPING
        and TEST_SKIN_SCRAPING not in sample.readings
        for sample in facts.rows(animal_id)
    )
    skin_open = at_the_lab or any(
        want.key in MANGE_KEYS
        or want.key == SKIN_SCRAPING_KEY
        or (want.key == RESAMPLE_KEY and want.args.get("kind") == SKIN_SCRAPING)
        for want in others
    )
    due = [item for item in waiting if item.kind != "ITCHY_CRUSTED" or not skin_open]
    if due:
        found.append(
            Want(
                FINDING_VET_KEY,
                animal_id,
                min(item.found_on for item in due),
                tuple(dict.fromkeys(f"inspection:{item.inspection_id}" for item in due)),
                {
                    "findings": sorted({item.kind for item in due}),
                    "batch_id": due[0].batch_id,
                },
                first=all(item.kind != "ITCHY_CRUSTED" for item in due),
            )
        )
    return found


def _scours_wants(facts: Facts, animal_id: int) -> list[Want]:
    """R4: a scouring bought kid of 3 weeks to 6 months gets the coccidiostat,
    fluids and a dung sample the same day, the whole pen when two or more
    scour; one of unknown age is shown to the vet too, who asks her age."""
    row = facts.arrivals[animal_id]
    if "DIARRHOEA" not in row.signs:
        return []

    def needs(other: int, on: date) -> tuple[bool, bool]:
        dob = quarantine_dob(facts.animals[other]) if other in facts.animals else None
        if dob is None:
            return True, True
        old_enough = dob <= on - timedelta(days=KID_SCOURS_COCCIDIOSTAT_MIN_AGE_DAYS)
        return old_enough and dob > add_months(on, -KID_SCOURS_COCCIDIOSTAT_MAX_AGE_MONTHS), False

    wanted, unknown = needs(animal_id, row.on)
    if not wanted:
        return []
    kids = [
        other
        for other, seen in facts.arrivals.items()
        if seen.inspection_id == row.inspection_id
        and "DIARRHOEA" in seen.signs
        and needs(other, seen.on) == (True, False)
    ]
    args: dict[str, object] = {"batch_id": row.batch_id}
    if unknown:
        args["age_unknown"] = True
    elif len(kids) > 1:
        args["pen"] = True
    return [
        Want(
            KID_SCOURS_VET_KEY,
            animal_id,
            row.on,
            (f"inspection:{row.inspection_id}",),
            args,
            first=True,
        )
    ]


def separation_wants(facts: Facts) -> list[Want]:
    """R2 (11), R3, OD-3: an intact male of 4 months or more is penned apart
    while a female of 3 months or more is in the shed: when he turns 4 months
    there, and each time a check or the day-30 visit says the sexes are not
    apart."""
    goats = [facts.animals[goat] for goat in sorted(facts.present) if goat in facts.animals]
    grown = add_months(facts.day, -QUARANTINE_FEMALE_SEPARATION_AGE_MONTHS)
    if not any(
        goat.sex == "F" and ((dob := quarantine_dob(goat)) is None or dob <= grown)
        for goat in goats
    ):
        return []
    together: dict[int, tuple[date, int]] = {}
    here = {goat.purchase_batch_id for goat in goats}
    for check in sorted(facts.inspections.values(), key=lambda item: (item.on, item.id)):
        if check.voided or check.batch_id not in here:
            continue
        if check.sexes_apart:
            together.pop(check.batch_id, None)
        else:
            together[check.batch_id] = (check.on, check.id)
    found: list[Want] = []
    for male in goats:
        if male.sex != "M":
            continue
        dob = quarantine_dob(male)
        reached = (
            add_months(dob, QUARANTINE_MALE_SEPARATION_AGE_MONTHS) if dob is not None else None
        )
        if reached is not None and reached > facts.day:
            continue
        causes: list[tuple[date, str]] = [
            (max(on, reached or on), f"inspection:{check_id}") for on, check_id in together.values()
        ]
        entered = male.purchase_date or male.date_of_birth or date.min
        if reached is not None and reached > entered:
            causes.append((reached, f"age:{male.id}"))
        if causes:
            found.append(
                Want(
                    SEPARATE_MALE_KEY,
                    male.id,
                    max(on for on, _cause in causes),
                    tuple(dict.fromkeys(cause for _on, cause in sorted(causes))),
                    {},
                )
            )
    return found


def footbath_wants(facts: Facts) -> list[Want]:
    """R3: an arrival check that says the footbath was not done asks for it
    the next morning."""
    here = {
        facts.animals[goat].purchase_batch_id for goat in facts.present if goat in facts.animals
    }
    return [
        Want(
            FOOTBATH_KEY,
            None,
            check.on + ONE_DAY,
            (f"inspection:{check.id}",),
            {},
            batch_id=check.batch_id,
        )
        for check in facts.inspections.values()
        if check.kind == INSPECTION_ARRIVAL
        and not check.voided
        and check.footbath_done is False
        and check.batch_id in here
    ]


# ---------------------------------------------------------------------------
# A Johne's positive's duties
# ---------------------------------------------------------------------------
def johnes_duty_wants(facts: Facts, animal_id: int, others: Sequence[str]) -> list[Want]:
    """R45: she is segregated today while she is on the farm (a positive or an
    unconfirmed reactor), reported in writing, and her source flock's other
    goats are listed for the owner (``others``: their tags): once per positive
    sample."""
    state = johnes_state(facts.rows(animal_id))
    deciding = state.positive if state.positive is not None else state.reactor
    if deciding is None:
        return []
    said = facts.results.get(deciding)
    sample_id = said.sample_id if said is not None else 0
    on = _read_on(facts, animal_id, deciding) or facts.day
    tag = facts.animals[animal_id].tag_number[:50]
    source = (f"johnes:{animal_id}",)
    found: list[Want] = []
    if facts.active(animal_id) and not _finished_for(
        facts, JOHNES_SEGREGATE_KEY, "sample_id", sample_id
    ):
        found.append(
            Want(
                JOHNES_SEGREGATE_KEY,
                animal_id,
                on,
                source,
                {
                    "tag": tag,
                    "kind": "positive" if state.positive is not None else "reactor",
                    "sample_id": sample_id,
                },
            )
        )
    if state.positive is None:
        return found
    if _still_reported(facts, JOHNES_REPORT_KEY, animal_id, on) and not _finished_for(
        facts, JOHNES_REPORT_KEY, "sample_id", sample_id
    ):
        found.append(
            Want(
                JOHNES_REPORT_KEY,
                animal_id,
                on,
                source,
                {"tag": tag, "sample_id": sample_id, "dedupe": f"animal:{animal_id}"},
            )
        )
    if (
        others
        and _still_reported(facts, JOHNES_SOURCE_GOATS_KEY, animal_id, on)
        and not _finished_for(facts, JOHNES_SOURCE_GOATS_KEY, "sample_id", sample_id)
    ):
        found.append(
            Want(
                JOHNES_SOURCE_GOATS_KEY,
                animal_id,
                on,
                source,
                {
                    "tag": tag,
                    "tags": list(others),
                    "sample_id": sample_id,
                    "dedupe": f"animal:{animal_id}",
                },
            )
        )
    return found


# ---------------------------------------------------------------------------
# The shed's skin course (R58, R60)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SkinCause:
    """One live reason to treat the shed: a goat found with ticks, lice or the
    signs of mange, or a goat's first positive scraping."""

    animal_id: int
    exposed_from: date
    found_on: date
    source: str
    load: int | None


@dataclass
class SkinCourse:
    """One goat's course: exposed since, the first day a dose counts, the live
    causes that reach her, the doses that count, her last dose of any, the
    last one before her first that counts, and her last treatment of all when
    the ticks survived it (she is owed it again)."""

    since: date
    start: date
    causes: list[SkinCause] = field(default_factory=list)
    given: list[date] = field(default_factory=list)
    last: date | None = None
    before: date | None = None
    failed: FailedDose | None = None

    @property
    def sources(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(cause.source for cause in self.causes))

    @property
    def seen_from(self) -> date:
        """The day the parasites were found where she was."""
        return max(self.since, min(cause.found_on for cause in self.causes))

    @property
    def first_due(self) -> date:
        """The day her first treatment was (or is) due: never within 14 days
        of a dose given before it."""
        if self.before is None:
            return self.seen_from
        return max(self.seen_from, self.before + REPEAT)


def skin_causes(facts: Facts, answered: frozenset[str]) -> list[SkinCause]:
    """The live causes nobody answered."""

    def stay_from(animal_id: int, on: date) -> date | None:
        for stay in facts.stays.get(animal_id, ()):
            if stay.start <= on <= (stay.end or date.max):
                return stay.start
        return None

    found: list[SkinCause] = []

    def add(animal_id: int, on: date, source: str, load: int | None, fact: str) -> None:
        start = stay_from(animal_id, on)
        if start is not None and fact not in answered:
            found.append(SkinCause(animal_id, start, on, source, load))

    for item in facts.findings:
        if item.kind not in WARD_SKIN_FINDINGS or item.inspection_id is None:
            continue
        if item.kind == "ITCHY_CRUSTED" and item.cleared_on is not None:
            # Cleared by the vet: a positive scraping is a cause of its own.
            continue
        add(
            item.animal_id,
            item.found_on,
            f"inspection:{item.inspection_id}",
            item.batch_id,
            f"find:{item.animal_id}:{item.kind}",
        )
    for animal_id in sorted(facts.samples):
        course = mange_course(facts, animal_id) if animal_id in facts.animals else None
        if course is None:
            continue
        reading = course.first.readings[TEST_SKIN_SCRAPING]
        add(
            animal_id,
            course.first.on,
            course.cause,
            facts.animals[animal_id].purchase_batch_id,
            f"res:{course.first.id}:{TEST_SKIN_SCRAPING}:{reading.outcome}:",
        )
    return found


def skin_courses(facts: Facts, causes: Sequence[SkinCause]) -> dict[int, SkinCourse]:
    """Every goat in the shed that shares it with the parasites of a live
    cause, directly or through a goat not yet treated twice (or whose last
    treatment the ticks survived)."""
    days = {goat: [dose.day for dose in own] for goat, own in facts.acaricide.items()}
    courses: dict[int, SkinCourse] = {}
    for cause in causes:
        entries = sorted(
            (max(stay.start, cause.exposed_from), animal_id, stay.end)
            for animal_id, stays in facts.stays.items()
            for stay in stays
            if (stay.end or date.max) >= cause.exposed_from
        )
        until = cause.exposed_from
        for since, animal_id, end in entries:
            if since > until:
                continue
            start = max(since, cause.found_on - LOOK_BACK)
            own = counted(days.get(animal_id, ()), start)
            clean = own[1] if len(own) > 1 else date.max
            if survived_last(facts, animal_id) is not None:
                # A tick recheck found them alive on her since.
                clean = date.max
            until = max(until, min(clean, end or date.max))
            if end is not None or not facts.in_shed(animal_id):
                continue
            course = courses.setdefault(animal_id, SkinCourse(since, start))
            course.since = max(course.since, since)
            course.start = max(course.start, start)
            course.causes.append(cause)
    for animal_id, course in courses.items():
        every = sorted(set(days.get(animal_id, ())))
        course.given = counted(every, course.start)
        course.last = every[-1] if every else None
        earlier = [day for day in every if not course.given or day < course.given[0]]
        course.before = earlier[-1] if earlier else None
        course.failed = survived_last(facts, animal_id)
    return courses


def survived_last(facts: Facts, animal_id: int) -> FailedDose | None:
    """Her last tick or mite treatment in this stay in the shed, when the ticks
    survived it and nothing was given since."""
    came = max((stay.start for stay in facts.stays.get(animal_id, ())), default=date.min)
    given = max((dose.day for dose in facts.acaricide.get(animal_id, ())), default=date.min)
    return max(
        (
            dose
            for dose in facts.failed_dips.get(animal_id, ())
            if dose.day >= came and dose.day > given
        ),
        key=lambda dose: (dose.day, dose.found_on, dose.check_id),
        default=None,
    )


@dataclass(frozen=True)
class SkinRound:
    """Goats whose first treatment was asked for the same day and given within a
    week, together: their repeat falls 14 days after the round's last first dose,
    or with the first second treatment given (a shed's dip takes two days)."""

    name: str
    repeat_due: date
    ended: date
    start: date
    # The last day a goat of the round had her second (None: one still owes it).
    over: date | None


def _rounds(courses: Mapping[int, SkinCourse]) -> dict[int, SkinRound]:
    """{goat: her round} of every goat with a first treatment. One dosed more
    than a week after the others (left out of the first treatment, put off, or
    dosed again after a void) is a round of her own: her late first dose never
    moves theirs."""
    members: dict[tuple[date, date], list[int]] = defaultdict(list)
    for animal_id, course in courses.items():
        if course.given:
            members[(course.start, course.first_due)].append(animal_id)
    found: dict[int, SkinRound] = {}
    for (start, first_due), goats in members.items():
        waiting = sorted(goats, key=lambda goat: (courses[goat].given[0], goat))
        name = f"{start.isoformat()}/{first_due.isoformat()}"
        while waiting:
            opened = courses[waiting[0]].given[0]
            together = [goat for goat in waiting if courses[goat].given[0] <= opened + ROUND_SPREAD]
            ended = courses[together[-1]].given[0]
            seconds = [day for goat in together for day in courses[goat].given[1:2]]
            round_ = SkinRound(
                name if len(waiting) == len(goats) else f"{name}/{opened.isoformat()}",
                min([ended + REPEAT, *seconds]),
                ended,
                start,
                max(seconds) if len(seconds) == len(together) else None,
            )
            found |= dict.fromkeys(together, round_)
            waiting = waiting[len(together) :]
    return found


@dataclass(frozen=True)
class ShedSoFar:
    """The shed's treatments so far: the first one that counts; of the first
    treatments the ticks survived, the earliest and the last day they were found
    alive; and, by failed tick check, the shed's repeat its goats are treated
    again on when one of them had a treatment that counts before it (none: it is
    their first treatment that is given again). Read from every goat of the failed
    treatment, those treated again since included: the first of them to be dipped
    never moves the others to another duty."""

    begun: date | None
    lost: date | None
    alive_on: date | None
    repeats: Mapping[int, str]


def _shed_so_far(
    facts: Facts, courses: Mapping[int, SkinCourse], rounds: Mapping[int, SkinRound]
) -> ShedSoFar:
    begun = [course.given[0] for course in courses.values() if course.given]
    lost: list[FailedDose] = []
    repeats: dict[int, str] = {}
    for animal_id, course in courses.items():
        for dose in facts.failed_dips.get(animal_id, ()):
            if dose.day < course.start:
                continue
            if course.given and course.given[0] < dose.day:
                name = rounds[animal_id].name
                repeats[dose.check_id] = min(repeats.get(dose.check_id, name), name)
            else:
                lost.append(dose)
    return ShedSoFar(
        min(begun, default=None),
        min((dose.day for dose in lost), default=None),
        max((dose.found_on for dose in lost), default=None),
        repeats,
    )


def shed_courses(facts: Facts, decided: Decisions) -> dict[int, SkinCourse]:
    """The skin course of every goat in the shed its parasites reach, unless the
    owner skipped it."""
    answered = frozenset(decided.answered.get(("skin", None), set()))
    return skin_courses(facts, skin_causes(facts, answered))


def skin_wants(facts: Facts, decided: Decisions) -> list[Want]:
    """R58: two treatments 14 or more days apart for every goat the parasites
    reach, one the ticks survived given again (see the module docstring and that
    of services/quarantine_treatments)."""
    courses = shed_courses(facts, decided)
    if not courses:
        return []
    rounds = _rounds(courses)
    shed = _shed_so_far(facts, courses, rounds)
    found: list[Want] = []
    for animal_id, course in sorted(courses.items()):
        if len(course.given) >= 2 and course.failed is None:
            continue
        hers = decided.answered.get(("skin", animal_id), set())
        asked = identities(facts, course.sources, SKIN_TREATMENT_KEY, {}, animal_id)
        if asked <= hers:
            continue
        entries = decided.left_out.get(("skin", animal_id), [])
        declined = [
            dose.day
            for dose in facts.declined.get(animal_id, ())
            if dose.day >= course.start and dose.substances & frozenset(ACARICIDES)
        ]
        dipped = _dipped(facts, animal_id)
        outs = [
            entry
            for entry in entries
            if _about(facts, animal_id, course, entry)
            and not any(entry.overtaken(day) for day in dipped)
        ]
        want = _skin_want(facts, animal_id, course, courses, rounds, shed, outs, declined)
        if want is not None:
            want = _with_her_reason(facts, want, entries)
            found.append(_with_the_drug(facts, want, course))
    return found


def _about(facts: Facts, animal_id: int, course: SkinCourse, said: LeftOut) -> bool:
    """Whether a decision to leave her out is about these causes. It answers those
    it was said of. A newer one it answers too when it puts her off to a day after
    it was found (she is sick until then, whatever a new load brought), or leaves
    her out of a first treatment nobody has had since: the same dip is for both."""
    newer = [
        cause.found_on
        for cause in course.causes
        if not identities(facts, [cause.source], SKIN_TREATMENT_KEY, {}, animal_id) <= said.facts
    ]
    if not newer or said.on is None:
        return not newer
    if said.again_on is not None:
        return said.again_on > max(newer)
    given = (day for goat in facts.stays for day in _dipped(facts, goat))
    return said.key == SKIN_TREATMENT_KEY and not any(said.on <= day < max(newer) for day in given)


def _with_the_drug(facts: Facts, want: Want, course: SkinCourse) -> Want:
    """What her duty says of the drug (R60): the ticks survived the one of the
    treatment it gives again (``retreat``), or an earlier one on this farm, and
    the farm's next one is used (services/tick_checks)."""
    before = facts.tick_failure
    # Left out of the treatment given again, she is asked about at the shed's repeat.
    lost = course.failed if want.args.get("retreat") else None
    if lost is None and before is None:
        return want
    told: dict[str, object] = {"next": facts.tick_drug}
    if lost is not None:
        told |= {
            "failed": list(lost.substances),
            "failed_on": lost.found_on.isoformat(),
        }
        causes = (*want.causes, f"tick:{lost.check_id}")
        return replace(want, args={**want.args, **told}, causes=causes)
    if before is not None:
        told |= {"failed": [before.substance], "failed_on": before.on.isoformat()}
    return replace(want, args={**want.args, **told})


def _with_her_reason(facts: Facts, want: Want, entries: Iterable[LeftOut]) -> Want:
    """A goat somebody left out for good and the app asks about again (the
    shed's repeat, a new finding): the duty says so, with the reason, until she
    is treated. Her form starts without her tick."""
    said = standing_word(facts, want.animal_id or 0, entries)
    if said is None or said.on is None or said.again_on is not None:
        return want
    before = {
        "animal_id": want.animal_id,
        "tag": said.tag,
        "reason": said.reason,
        "on": said.on.isoformat(),
    }
    return replace(want, args={**want.args, "left_out_before": [before]})


def standing_word(facts: Facts, animal_id: int, entries: Iterable[LeftOut]) -> LeftOut | None:
    """The last decision to leave her out of the shed's skin treatment, unless she
    came to the shed, or was treated all the same, since."""
    said = last_word(entries)
    came = max((stay.start for stay in facts.stays.get(animal_id, ())), default=date.min)
    if said is None or said.on is None or said.on < came:
        return None
    return None if any(said.overtaken(day) for day in _dipped(facts, animal_id)) else said


def _dipped(facts: Facts, animal_id: int) -> list[date]:
    """Every day she had a tick or mite treatment, those the ticks survived too."""
    good = [dose.day for dose in facts.acaricide.get(animal_id, ())]
    return good + [lost.day for lost in facts.failed_dips.get(animal_id, ())]


def _skin_args(floor: date, **more: object) -> dict[str, object]:
    return {"treat_from": floor.isoformat(), **more}


def _skin_want(
    facts: Facts,
    animal_id: int,
    course: SkinCourse,
    courses: Mapping[int, SkinCourse],
    rounds: Mapping[int, SkinRound],
    shed: ShedSoFar,
    outs: Sequence[LeftOut],
    declined: Sequence[date],
) -> Want | None:
    """Her next skin treatment (``outs``: the decisions to leave her out of the
    treatments of these very causes that no dose has overtaken; the last one
    stands)."""
    if course.failed is not None:
        lost = course.failed
        said = last_word(outs)
        if (said is None or said.again_on is not None) and max(declined, default=lost.day) <= (
            lost.day
        ):
            return _given_again(animal_id, course, lost, shed, said)
        # Left out of the treatment given again: of her first one, she is asked
        # about at the shed's repeat; of her second, or of a voided dose nobody
        # asks for again, no more.
        if course.given or said is None or said.key != SKIN_TREATMENT_KEY:
            return None
    if course.given:
        first = course.given[0]
        said = last_word(entry for entry in outs if entry.key != SKIN_TREATMENT_KEY)
        if (said is not None and said.again_on is None) or (declined and max(declined) > first):
            return None
        return _second_treatment(
            facts,
            animal_id,
            courses,
            rounds,
            shed.begun,
            said.again_on if said is not None else None,
        )
    said = last_word(outs)
    again = said.again_on if said is not None else None
    out_of_first = said is not None and again is None and said.key == SKIN_TREATMENT_KEY
    if again is None and ((said is not None and not out_of_first) or declined):
        return None
    asked = course.first_due
    own_load = any(
        cause.load is not None and cause.load == facts.animals[animal_id].purchase_batch_id
        for cause in course.causes
    )
    came_late = shed.begun is not None and course.since > shed.begun and not own_load
    if (came_late or out_of_first) and again is None:
        # A goat that came after the first treatment, or was left out of it,
        # joins the next repeat of the shed, and gets her second later: a
        # leave-out answers one treatment, never the course (R58 (3)).
        joins = sorted(
            (max(round_.repeat_due, course.since), round_.name, round_)
            for goat, round_ in rounds.items()
            if goat != animal_id and (round_.over is None or course.since <= round_.over)
        )
        for due, name, round_ in joins:
            if course.last is not None and due < course.last + REPEAT:
                continue
            return Want(
                SKIN_REPEAT_KEY,
                animal_id,
                due,
                course.sources,
                _skin_args(
                    course.start,
                    treated_after=round_.ended.isoformat(),
                    counts_from={str(animal_id): course.start.isoformat()},
                    round=name,
                ),
                name,
            )
    if out_of_first:
        return None
    if again is not None:
        asked = max(asked, again)
    elif course.before is not None and asked > course.seen_from:
        # Treated before these parasites came: again 14 days after that dose,
        # on the shed's repeat, never before.
        name = f"{course.start.isoformat()}/{asked.isoformat()}"
        return Want(
            SKIN_REPEAT_KEY,
            animal_id,
            asked,
            course.sources,
            _skin_args(
                course.seen_from,
                treated_after=course.before.isoformat(),
                counts_from={str(animal_id): course.start.isoformat()},
                round=name,
            ),
            name,
        )
    # She came after a first treatment the ticks survived: she is treated with the
    # others when it is given again, never overdue from a day before it.
    with_them = shed.lost is not None and course.since > shed.lost and not own_load
    if with_them and shed.alive_on is not None:
        asked = max(asked, shed.alive_on)
    return Want(
        SKIN_TREATMENT_KEY,
        animal_id,
        asked,
        course.sources,
        _skin_args(
            course.seen_from,
            counts_from={str(animal_id): course.start.isoformat()},
        ),
        first=course.last is None and again is None and not with_them,
    )


def _given_again(
    animal_id: int, course: SkinCourse, lost: FailedDose, shed: ShedSoFar, said: LeftOut | None
) -> Want:
    """The treatment the ticks survived, asked again from the day they were found
    alive (put off: on the day given), and never within 14 days of a dose that
    counts. Every goat of that treatment is on one duty (IR25, R60)."""
    due = max(
        lost.found_on,
        course.last + REPEAT if course.last is not None else lost.found_on,
        (said.again_on if said is not None else None) or lost.found_on,
    )
    floor = course.given[0] + REPEAT if len(course.given) == 1 else course.start
    args = _skin_args(
        course.start,
        counts_from={str(animal_id): max(floor, lost.day + ONE_DAY).isoformat()},
        retreat=True,
    )
    name = shed.repeats.get(lost.check_id)
    if name is None:
        return Want(SKIN_TREATMENT_KEY, animal_id, due, course.sources, args)
    args |= {"treated_after": lost.day.isoformat(), "round": name}
    return Want(SKIN_REPEAT_KEY, animal_id, due, course.sources, args, name)


def _second_treatment(
    facts: Facts,
    animal_id: int,
    courses: Mapping[int, SkinCourse],
    rounds: Mapping[int, SkinRound],
    begun: date | None,
    again: date | None,
) -> Want:
    """Her second: with her round, never within 14 days of her first; dosed
    again too early, 14 days after her own last dose (the whole round moves when
    every goat of it that still owes hers was); put off, on the day given."""
    course, mine = courses[animal_id], rounds[animal_id]
    floor = course.given[0] + REPEAT
    owing = [
        goat for goat, round_ in rounds.items() if round_ == mine and len(courses[goat].given) == 1
    ]
    early = {
        goat: last
        for goat in owing
        if (last := courses[goat].last) is not None and last > courses[goat].given[0]
    }
    due = max(mine.repeat_due, floor)
    together = due == mine.repeat_due
    if animal_id in early:
        together = len(early) == len(owing)
        due = (max(early.values()) if together else early[animal_id]) + REPEAT
    if again is not None:
        together, due = False, max(due, again)
    name = mine.name if together else f"{mine.name}/{due.isoformat()}"
    args = _skin_args(
        course.start,
        treated_after=mine.ended.isoformat(),
        counts_from={str(animal_id): floor.isoformat()},
    )
    late = (
        begun is not None
        and course.since > begun
        and all(cause.load != facts.animals[animal_id].purchase_batch_id for cause in course.causes)
    )
    # The late goats' second is a duty of their batch. A herd goat isolated in the
    # shed has none: hers is the shed's repeat, on a duty of her own (repair 7: it
    # was never asked).
    if late and facts.home_of(animal_id) is not None:
        return Want(SKIN_REPEAT_LATE_KEY, animal_id, due, course.sources, args)
    args["round"] = name
    return Want(SKIN_REPEAT_KEY, animal_id, due, course.sources, args, name)


# ---------------------------------------------------------------------------
# All of them
# ---------------------------------------------------------------------------
def _asked_elsewhere(facts: Facts) -> set[tuple[int, str]]:
    """(goat, test) that an open scheduled sample step still asks: its own form
    takes the sample, so nothing is asked beside it."""
    found: set[tuple[int, str]] = set()
    through: dict[int, dict[int, SampleFact]] = defaultdict(dict)
    for rows in facts.samples.values():
        for row in rows:
            if row.task_id is not None and row.live:
                through[row.task_id][row.id] = row
    for task in (*facts.pending, *facts.busy.values()):
        if task.title_key not in (DUNG_SAMPLE_KEY, VET_VISIT_KEY):
            continue
        batch = facts.batches.get(task.purchase_batch_id or 0)
        if batch is None:
            continue
        on = max(facts.day, task.due_date)
        for animal_id in facts.present:
            goat = facts.animals.get(animal_id)
            if goat is None or goat.purchase_batch_id != batch.id:
                continue
            cohort = in_brucellosis_cohort(goat, batch, on)
            asks: list[tuple[str, str]] = []
            if task.title_key == DUNG_SAMPLE_KEY and cohort:
                asks.append((JOHNES_FAECES, TEST_JOHNES_PCR))
            if task.title_key == VET_VISIT_KEY:
                if cohort:
                    asks.append((SERUM, TEST_RBPT))
                if in_scan_list(goat, on):
                    asks.append((PREGNANCY_SCAN, TEST_PREGNANCY_SCAN))
            for kind, test in asks:
                if not any(
                    row.kind == kind and animal_id in row.goats for row in through[task.id].values()
                ):
                    found.add((animal_id, test))
    return found


def _tests_of(want: Want) -> set[str]:
    return {
        test
        for ask in goat_asks(want.key, want.animal_id or 0, "", want.args)
        for test in (*ask.tests, *ask.choices)
    }


def all_wants(
    facts: Facts,
    decided: Decisions,
    *,
    episodes: Mapping[int, Sequence[Episode]],
    source_goats: Mapping[int, Sequence[str]],
    more: Sequence[Want] = (),
) -> list[Want]:
    """Every want of the farm that nobody answered. ``more``: those the
    pregnancy rules (services/quarantine_pregnancy) and the home herd's test
    add."""
    retests = retest_wants(facts)
    owing = {want.animal_id for want in retests if want.animal_id is not None}
    # Her retest answers the home herd's test too (services/home_herd).
    added = [want for want in more if want.key != RBPT_KEY or want.animal_id not in owing]
    found: list[Want] = [
        *skin_wants(facts, decided),
        *(
            want
            for want in (*separation_wants(facts), *footbath_wants(facts), *added, *retests)
            if decided.stands(want)
        ),
    ]
    elsewhere = _asked_elsewhere(facts)
    for animal_id in sorted(facts.read):
        own = [
            *case_wants(facts, animal_id, episodes.get(animal_id, ())),
            *johnes_duty_wants(facts, animal_id, source_goats.get(animal_id, ())),
        ]
        if facts.active(animal_id):
            own += [
                *tick_fever_wants(facts, animal_id, decided),
                *mange_wants(facts, animal_id, decided),
                *johnes_wants(facts, animal_id),
                *scan_wants(facts, animal_id),
                *cohort_wants(facts, animal_id, owing),
            ]
            own += mating_wants(facts, animal_id, owing, own)
        bled = _bleeds(own)
        kept: list[Want] = []
        for want in own:
            if want.key in SAMPLE_KEYS and want.key not in CASE_KEYS:
                tests = _tests_of(want)
                if all((animal_id, test) in elsewhere for test in tests):
                    continue
                if bled and tests == {TEST_JOHNES_ELISA}:
                    # One blood sample answers both.
                    continue
            if decided.stands(want):
                kept.append(want)
        kept += [want for want in look_wants(facts, animal_id, kept) if decided.stands(want)]
        found.extend(kept)
    return found


def _bleeds(wants: Sequence[Want]) -> bool:
    return any(want.key == RESAMPLE_KEY and want.args.get("tests") == [TEST_RBPT] for want in wants)


def open_tests_of(task: Task, rows: Sequence[SampleFact], animal_id: int) -> list[str]:
    """What an open sample duty of the settle step still asks her: its asks no
    live row through it answers ('no sample today' included)."""
    key = task_ask_key(task) or ""
    mine = [row for row in rows if row.task_id == task.id and row.live]
    return [
        f"{ask.kind}:{','.join(ask.tests or ask.choices)}"
        for ask in goat_asks(key, animal_id, "", task.title_args or {})
        if not any(row.kind == ask.kind and animal_id in row.goats for row in mine)
    ]


__all__ = [
    "ARRIVAL_LATE_PREGNANT",
    "CASE_KEYS",
    "EVIDENCE_ONLY_PROBLEMS",
    "FARM_DUTY_KEYS",
    "GOAT_DUTY_KEYS",
    "HERD_TEST_SAMPLE_KEY",
    "MANGE_KEYS",
    "ONE_GOAT_KEYS",
    "OPEN_BUT_ARRIVAL_LATE_PREGNANT",
    "OPEN_BUT_RECORDED_PREGNANT",
    "OWNED_KEYS",
    "RECORDS_CONFLICT",
    "SAMPLE_KEYS",
    "SCAN_MUCH_EARLIER",
    "SHED_KEYS",
    "SKIN_KEYS",
    "SKIN_TREATMENT_KEY",
    "TREATMENT_KEYS",
    "Decisions",
    "JohnesState",
    "Want",
    "all_wants",
    "answered_by_person",
    "counted",
    "family",
    "identities",
    "johnes_state",
    "open_tests_of",
    "read_decisions",
    "retest_wants",
    "sample_again",
    "variant_of",
]
