"""The quarantine's one settle step (quarantine-v2 round B, repair 5; IR22-IR44).

Every write that may change what a goat needs in quarantine only stores its
facts, then calls ``settle_quarantine`` with the farm's day; the sweep calls it
once per farm. It works out from live evidence and from what people decided
what each goat still needs (services/quarantine_facts reads them,
services/quarantine_wants holds the rules) and makes the open duties say exactly
that. Nothing else books or closes a quarantine duty, except the one duty a
form answers (IR23). Run twice, it changes nothing the second time (IR22).

In order: the brucellosis cases and the disease bars they and the Johne's
results set (services/brucellosis_case, services/bars); her pregnancy
(services/quarantine_pregnancy); the wants and the duties; the tick re-treat of
a shed with no skin course (services/shed_retreat); the home herd's
blood test (services/home_herd); the re-breeding prompts a refusal held back;
then, per batch in the shed, the drenches, worm counts and missed doses
(services/quarantine_plan.ensure_catch_ups). A count that makes a goat meat
only, or no longer, has the first of these worked out once more.

**Duties.** A want matches an open duty of its key, variant and goat. A duty is
judged goat by goat and, for a sample, ask by ask: a goat it no longer needs is
taken off; one nobody needs is closed, DONE when it was answered (naming only
the goats that were), else skipped by the system with the reason. A treatment
whose goats are all treated waits for the crew's Done, and the next day's sweep
closes it; until then its words say which of its goats are still to be treated
(``treated_ids``). One whose goats were all left out closes at once: it asks
nobody. A duty a manager sent back is never closed. Its day follows the
evidence only: an overdue duty is never moved by a sweep.

**Locks** (R89, IR36). The caller holds the goats it acts for; this step takes
the farm's ward lock, then the batches in the shed, then the duties. It never
waits for a row it does not hold: a duty, case, bar or pregnancy of a goat
another request holds is written by the next settle (the 5-minute sweep).

It never reads the clock (IR44): ``day`` is the caller's farm day.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import Integer, and_, cast, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    Animal,
    AnimalBreedingBar,
    AnimalStatus,
    AnimalTestResult,
    AnimalTestSample,
    BrucellosisInvestigation,
    Bucket,
    BucketMove,
    Farm,
    PurchaseBatch,
    QuarantineFinding,
    Task,
    TaskCategory,
    TaskStatus,
    quarantine_step_spec,
)
from ..models.helpers import (
    QuarantineTaskSpec,
    left_out_for_good,
    left_out_words,
    treated_already,
)
from ..models.quarantine_results import (
    CONFIRMATION_TESTS,
    INCONCLUSIVE,
    INVESTIGATION_OPEN,
    NEGATIVE,
    POSITIVE,
    PREGNANCY_SCAN,
    TEST_JOHNES_ELISA,
    TEST_JOHNES_PCR,
    TEST_RBPT,
)
from ..utils import utcnow
from ._common import _add_protocol_task, _add_task, _clear_task_rejection
from .bars import DISEASE_BARS, settle_disease_bars
from .brucellosis_case import (
    CASE_ASK_MOVED_SKIP_REASON,
    CASE_CLOSED_SKIP_REASON,
    ORCHITIS,
    Episode,
    settle_cases,
)
from .quarantine_counts import COUNTED_SKIP_REASON, NO_DRENCH_SKIP_REASON
from .quarantine_drench_chains import POOL_TOO_LATE_SKIP_REASON
from .quarantine_duties import TAG_MAX, duty_text, has_own_text, twin_args, twin_title
from .quarantine_facts import (
    HORIZON_DAYS,
    TOUCHED_DAYS,
    Facts,
    load_facts,
    named_goats,
    named_tags,
)
from .quarantine_steps import (
    ANSWERED_CLOSURE,
    GOAT_LIST_EMPTY_SKIP_REASON,
    LEFT_OUT_CLOSURE,
    SOURCE_VOIDED_SKIP_REASON,
    WARD_STEP_MOVED_SKIP_REASON,
    _batch_in_the_shed,
    free_goats,
    goats_gone,
    lock_quarantine,
    system_skip,
    task_sources,
    try_lock_quarantine,
)
from .quarantine_treatments import Coverage, coverage_of
from .quarantine_wants import (
    ARRIVAL_LATE_PREGNANT,
    CASE_KEYS,
    FARM_DUTY_KEYS,
    GOAT_DUTY_KEYS,
    MANGE_KEYS,
    ONE_GOAT_KEYS,
    OPEN_BUT_ARRIVAL_LATE_PREGNANT,
    OWNED_KEYS,
    SAMPLE_KEYS,
    SHED_KEYS,
    SKIN_KEYS,
    TREATMENT_KEYS,
    Decisions,
    Want,
    all_wants,
    family,
    iso,
    johnes_state,
    open_tests_of,
    read_decisions,
    variant_of,
)
from .test_evidence import load_samples
from .test_results import (
    BRUCELLOSIS_DVO_REPORT_KEY,
    BRUCELLOSIS_HOME_HERD_TEST_KEY,
    BRUCELLOSIS_ISOLATE_KEY,
    DUNG_SAMPLE_KEY,
    FOOTBATH_KEY,
    HERD_TEST_SAMPLE_KEY,
    JOHNES_REPORT_KEY,
    JOHNES_RETEST_KEY,
    JOHNES_SEGREGATE_KEY,
    JOHNES_SOURCE_GOATS_KEY,
    RECORD_PREGNANCY_OWNER_KEY,
    RESAMPLE_KEY,
    RESCAN_KEY,
    SCAN_REVIEW_KEY,
    SKIN_REPEAT_KEY,
    TICK_FEVER_TREATMENT_KEY,
    VET_VISIT_KEY,
    same_flock_goats,
    task_ask_key,
)

NOT_NEEDED_SKIP_REASON = "Nothing asks for it any more"
LEFT_HERD_SKIP_REASON = "She is no longer in the herd"
PCR_READ_SKIP_REASON = "Her Johne's PCR has been read since"
JOHNES_GONE_SKIP_REASON = "The result that confirmed it was corrected"
SCANNED_EMPTY_SKIP_REASON = "She was scanned empty since: her records are checked on that duty"
# The evidence stopped asking for it: the goat may be there still, or leave later.
NOT_ASKED_SKIP_REASONS: frozenset[str] = frozenset(
    {
        CASE_ASK_MOVED_SKIP_REASON,
        CASE_CLOSED_SKIP_REASON,
        COUNTED_SKIP_REASON,
        JOHNES_GONE_SKIP_REASON,
        NOT_NEEDED_SKIP_REASON,
        NO_DRENCH_SKIP_REASON,
        PCR_READ_SKIP_REASON,
        POOL_TOO_LATE_SKIP_REASON,
        SCANNED_EMPTY_SKIP_REASON,
        SOURCE_VOIDED_SKIP_REASON,
    }
)
ANSWERED_NOTE = "Every goat it names has been seen to"
# What a rewrite of a duty keeps of its arguments: everything else is said
# again from the wants.
_KEPT_ARGS = ("left_out", "dedupe", "after_visit_id")
# What a skin treatment's duty says of the drug (quarantine_wants, R60).
_DRUG_ARGS = ("failed", "failed_on", "next", "retreat")
_REACTIONS = (POSITIVE, INCONCLUSIVE)


# How far a settle plans each batch. DOSES: its conditional drenches, worm
# counts and missed doses. DERIVED (the release): not the missed doses (one
# nobody gave by day 45 is owed after it, R26), nor the first test of a goat
# that only now joined the breeding cohort: the herd asks it after the release,
# and she is not bred before its negative (services/exits). NOTHING: a write
# that gives no dose and no count (a duty's Done, skip or 'sent back', a load
# that just arrived), so the next record or sweep does it.
Plan = Literal["DOSES", "DERIVED", "NOTHING"]


@dataclass
class Settled:
    """What one settle step wrote: the duties it made, those it closed, the
    goats whose case, bars or pregnancy changed, and how many rows changed."""

    created: list[int] = field(default_factory=list)
    closed: list[int] = field(default_factory=list)
    goats: set[int] = field(default_factory=set)
    changed: int = 0

    @property
    def total(self) -> int:
        return len(self.created) + len(self.closed) + self.changed


# ---------------------------------------------------------------------------
# Reconciling the duties
# ---------------------------------------------------------------------------
def _listed(value: object) -> list[object]:
    return list(value) if isinstance(value, list) else []


def _merged_args(key: str, wants: Sequence[Want], counts: Mapping[str, str]) -> dict[str, object]:
    """A duty's arguments from its goats' wants (``counts``: from which day a
    dose counts, for the goats already treated on it; ``left_out_before``: those
    of them an earlier treatment left out, with the reason)."""
    args: dict[str, object] = dict(wants[0].args)
    before = [item for want in wants for item in _listed(want.args.get("left_out_before"))]
    args.pop("left_out_before", None)
    if before:
        args["left_out_before"] = before
    for name in _DRUG_ARGS:
        args.pop(name, None)
    told = [want.args for want in wants if "next" in want.args]
    if told:
        # The drug the ticks survived: that of its goats' own last treatment first.
        lead = max(told, key=lambda item: (bool(item.get("retreat")), str(item["failed_on"])))
        args |= {name: lead[name] for name in _DRUG_ARGS if name in lead}
    if key in SKIN_KEYS:
        args["treat_from"] = min(str(want.args["treat_from"]) for want in wants)
        after = [str(want.args["treated_after"]) for want in wants if "treated_after" in want.args]
        if after:
            args["treated_after"] = max(after)
        every = dict(counts)
        for want in wants:
            own = want.args.get("counts_from")
            every |= (
                {str(goat): str(day) for goat, day in own.items()} if isinstance(own, dict) else {}
            )
        args["counts_from"] = {goat: every[goat] for goat in sorted(every, key=int)}
    if key in SKIN_KEYS | MANGE_KEYS:
        args["asked_from"] = max(want.due_from for want in wants).isoformat()
    causes = list(dict.fromkeys(cause for want in wants for cause in want.causes))
    return {**args, "source": causes[0], "sources": causes}


def _treated_args(treated: Collection[int], goats: Collection[int]) -> dict[str, object]:
    """``treated_ids``: the goats of an open duty whose treatment is recorded."""
    ids = sorted(set(treated) & set(goats))
    return {"treated_ids": ids} if ids else {}


class _Board:
    """The farm's open duties of the settle step against the wants."""

    def __init__(
        self,
        db: AsyncSession,
        facts: Facts,
        wants: Sequence[Want],
        out: Settled,
        *,
        sweep: bool,
        actor_id: int | None,
        first_tests: bool = True,
    ) -> None:
        self.db = db
        self.facts = facts
        self.out = out
        self.sweep = sweep
        self.actor_id = actor_id
        self.first_tests = first_tests
        self.open: dict[tuple[str, str, int | None], Want] = {}
        for want in wants:
            goat = want.animal_id if want.animal_id is not None else -(want.batch_id or 0)
            self.open.setdefault((want.key, want.variant, goat), want)
        self.day = facts.day

    # -- matching --------------------------------------------------------
    def _here(self, task: Task, animal_id: int) -> bool:
        """She is where this duty asks for her."""
        if task.purchase_batch_id is not None:
            return self.facts.in_shed(animal_id)
        if task.title_key == HERD_TEST_SAMPLE_KEY and self.facts.in_shed(animal_id):
            return self.facts.batch_of(animal_id) is None
        return self.facts.active(animal_id)

    def _home(self, key: str, animal_id: int) -> PurchaseBatch | None:
        """The batch a duty of hers in the shed is linked to (None: a duty of her
        own). A sample's form lists the batch's bought goats, so a kid born there
        has her own; a treatment names her under her dam's."""
        if not self.facts.in_shed(animal_id):
            return None
        if key in SAMPLE_KEYS:
            return self.facts.batch_of(animal_id)
        return self.facts.home_of(animal_id)

    def _linked_right(self, task: Task, key: str, animal_id: int) -> bool:
        """The duty's batch link is the one her want would be booked with."""
        if key in SHED_KEYS or key not in SAMPLE_KEYS | TREATMENT_KEYS:
            return True
        home = self._home(key, animal_id)
        return task.purchase_batch_id == (home.id if home is not None else None)

    def _match(self, task: Task, key: str, animal_id: int) -> tuple[str, str, int | None] | None:
        args = task.title_args or {}
        exact = (key, variant_of(key, args), animal_id)
        if exact in self.open:
            return exact
        if key == SKIN_REPEAT_KEY:
            return next(
                (name for name in self.open if name[0] == SKIN_REPEAT_KEY and name[2] == animal_id),
                None,
            )
        if key in SAMPLE_KEYS:
            # Her sample of this very duty was voided while it is still open:
            # its own form takes it again, no other duty does.
            asked = family(key, args)
            for name, want in self.open.items():
                if (
                    name[2] == animal_id
                    and want.key in (RESAMPLE_KEY, RESCAN_KEY)
                    and want.why == "VOIDED"
                    and family(want.key, want.args) == asked
                    and self._still_asks(task, animal_id)
                ):
                    return name
        return None

    def _still_asks(self, task: Task, animal_id: int) -> bool:
        return bool(open_tests_of(task, self.facts.rows(animal_id), animal_id))

    def _sampled(self, task: Task) -> set[int]:
        """The goats with a live row through this duty."""
        return {
            animal_id
            for animal_id in named_goats(task)
            if any(row.task_id == task.id and row.live for row in self.facts.rows(animal_id))
        }

    def _coverage(self, task: Task, key: str) -> Coverage:
        facts = self.facts
        listed = [
            facts.animals[goat]
            for goat in named_goats(task)
            if goat in facts.animals and facts.in_shed(goat)
        ]
        doses = (
            facts.acaricide
            if key in SKIN_KEYS
            else facts.tick_fever
            if key == TICK_FEVER_TREATMENT_KEY
            else facts.ivermectin
        )
        return coverage_of(task, listed, doses)

    def _due_on(self, task: Task, want: Want) -> date:
        """The day of this duty for her: the evidence's, never moved only
        because time went by."""
        due, asked = task.due_date, want.due_from
        if want.on is not None:
            return due if due >= asked else want.on
        need = asked if want.first else max(asked, self.day)
        if due < asked:
            return due if want.key in SHED_KEYS and asked <= self.day else asked
        return min(due, need)

    # -- each open duty ---------------------------------------------------
    async def judge(self, task: Task) -> None:
        key = task_ask_key(task) or ""
        args = task.title_args or {}
        if key not in OWNED_KEYS or args.get("kind") == "FEC_POOLED":
            return
        if key not in SAMPLE_KEYS and key not in TREATMENT_KEYS:
            await self._judge_look(task, key)
            return
        named = named_goats(task)
        sent_back = task.rejected_at is not None
        done: set[int]
        treated: dict[int, date] = {}
        if key in SAMPLE_KEYS:
            done = {goat for goat in self._sampled(task) if not self._still_asks(task, goat)}
        else:
            covered = self._coverage(task, key)
            treated = dict(covered.covered)
            done = set(treated) | (covered.left_out & set(named))
        kept: dict[int, tuple[tuple[str, str, int | None], Want]] = {}
        for goat in named:
            if (
                goat in done
                or not self._here(task, goat)
                or not self._linked_right(task, key, goat)
            ):
                continue
            name = self._match(task, key, goat)
            if name is not None:
                kept[goat] = (name, self.open[name])
        touched = sent_back or (key in SAMPLE_KEYS and bool(self._sampled(task)))
        due = task.due_date
        if kept and not touched:
            days_of: dict[date, list[int]] = defaultdict(list)
            for goat, (_name, want) in kept.items():
                days_of[self._due_on(task, want)].append(goat)
            due = due if due in days_of else min(days_of)
            kept = {goat: kept[goat] for goat in days_of[due]}
        if kept and key in SHED_KEYS and task.purchase_batch_id is not None:
            due = self._joiners(task, key, kept, due, movable=not touched)
            if all(self.facts.home_of(goat) is None for goat in kept):
                # Only a herd goat isolated in the shed is still owed it: hers
                # is her own duty, and no batch waits for it.
                kept = {}
        for name, _want in kept.values():
            self.open.pop(name, None)
        if not kept:
            await self._close(task, key, named, done, treated)
            return
        wants = [kept[goat][1] for goat in sorted(kept)]
        if task.purchase_batch_id is None:
            self._rewrite_own(task, wants[0], due)
            return
        stay = set(kept) | {goat for goat in done if self._here(task, goat)}
        await self._rewrite_step(task, key, wants, stay, due, treated)

    def _joiners(
        self,
        task: Task,
        key: str,
        kept: dict[int, tuple[tuple[str, str, int | None], Want]],
        due: date,
        *,
        movable: bool,
    ) -> date:
        """A goat newly owed the same shed treatment by the same day joins it, and
        so does every goat owed it by today once the duty is due: the shed is
        treated together, on one duty of the first of their days (``_shed_days``).
        Returns that day."""
        variants = {want.variant for _name, want in kept.values()}
        first = due
        for name, want in list(self.open.items()):
            goat = want.animal_id
            if name[0] != key or goat is None or goat in kept or want.variant not in variants:
                continue
            hers = self._due_on(task, want)
            owed_now = movable and max(due, want.due_from) <= self.day
            if (hers == due or owed_now) and self.facts.in_shed(goat):
                kept[goat] = (name, want)
                first = min(first, hers)
        return first

    async def _close(
        self,
        task: Task,
        key: str,
        named: Sequence[int],
        done: set[int],
        treated: Mapping[int, date],
    ) -> None:
        """Nobody it names is still owed it."""
        here = [goat for goat in named if self._here(task, goat)]
        if task.rejected_at is not None and here:
            return
        sampled = self._sampled(task) if key in SAMPLE_KEYS else set()
        if sampled:
            await self._answered(task, key, [goat for goat in named if goat in sampled])
            return
        seen_to = [goat for goat in here if goat in done] if key in TREATMENT_KEYS else []
        if set(seen_to) & set(treated):
            # Its Done is the crew's; the next day's sweep closes it.
            finished_on = max([*treated.values(), *self._left_out_on(task)])
            await self._rewrite_names(task, key, seen_to, treated)
            if self.sweep and finished_on < self.day:
                await self._answered(task, key, seen_to)
            return
        if seen_to and set(seen_to) == set(here):
            self._everyone_left_out(task, seen_to)
            return
        self._skip(task, self._why_dropped(task, key, named))

    @staticmethod
    def _left_out_on(task: Task) -> list[date]:
        rows = _listed((task.title_args or {}).get("left_out"))
        days = (iso(row.get("on")) for row in rows if isinstance(row, dict))
        return [day for day in days if day is not None]

    def _everyone_left_out(self, task: Task, goats: Sequence[int]) -> None:
        """Somebody left out every goat of it still there, and none was treated on
        it: it asks nobody from this moment, and says why in that person's words."""
        args = task.title_args or {}
        task.title_args = {**args, "closure": LEFT_OUT_CLOSURE}
        self._skip(task, left_out_words(args.get("left_out"), goats))

    async def _answered(self, task: Task, key: str, goats: Sequence[int]) -> None:
        if goats and set(goats) != set(named_goats(task)):
            await self._rewrite_names(task, key, goats, ())
        task.status = TaskStatus.DONE.value
        task.completed_by_id = None
        task.completed_at = utcnow()
        _clear_task_rejection(task)
        task.title_args = {
            **(task.title_args or {}),
            "system_note": ANSWERED_NOTE,
            "closure": ANSWERED_CLOSURE,
        }
        self.out.closed.append(task.id)

    def _skip(self, task: Task, reason: str) -> None:
        system_skip(task, reason)
        self.out.closed.append(task.id)

    def _why_dropped(self, task: Task, key: str, named: Sequence[int]) -> str:
        facts = self.facts
        if named and not any(self._here(task, goat) for goat in named):
            if task.purchase_batch_id is not None:
                return GOAT_LIST_EMPTY_SKIP_REASON
            if not any(facts.active(goat) for goat in named):
                return LEFT_HERD_SKIP_REASON
        if key in CASE_KEYS and (task.title_args or {}).get("investigation_id"):
            still_open = any(
                case.status == INVESTIGATION_OPEN
                for goat in named
                for case in facts.cases.get(goat, ())
            )
            return CASE_ASK_MOVED_SKIP_REASON if still_open else CASE_CLOSED_SKIP_REASON
        if key in (BRUCELLOSIS_ISOLATE_KEY, BRUCELLOSIS_DVO_REPORT_KEY):
            return CASE_CLOSED_SKIP_REASON
        if key == SCAN_REVIEW_KEY and any(
            (key, OPEN_BUT_ARRIVAL_LATE_PREGNANT, goat) in self.open for goat in named
        ):
            return SCANNED_EMPTY_SKIP_REASON
        if key in (JOHNES_SEGREGATE_KEY, JOHNES_REPORT_KEY, JOHNES_SOURCE_GOATS_KEY):
            return JOHNES_GONE_SKIP_REASON
        live = {
            f"result:{reading.result_id}"
            for goat in named
            for row in facts.rows(goat)
            for reading in row.readings.values()
        }
        live |= {f"sample:{row.id}" for goat in named for row in facts.rows(goat) if row.live}
        live |= {f"inspection:{row.inspection_id}" for row in facts.arrivals.values()}
        if not set(task_sources(task)) & live:
            return SOURCE_VOIDED_SKIP_REASON
        if key == JOHNES_RETEST_KEY and any(
            row.own and row.outcome(TEST_JOHNES_PCR) in (POSITIVE, NEGATIVE)
            for goat in named
            for row in facts.rows(goat)
        ):
            return PCR_READ_SKIP_REASON
        return NOT_NEEDED_SKIP_REASON

    async def _judge_look(self, task: Task, key: str) -> None:
        """A duty about one goat, or a batch's or the farm's own."""
        named = named_goats(task)
        goat = named[0] if named else -(task.purchase_batch_id or 0)
        name = (key, variant_of(key, task.title_args or {}), goat)
        want = self.open.get(name)
        if want is not None and key in GOAT_DUTY_KEYS and not self.facts.active(goat):
            want = None
        if want is None:
            if task.rejected_at is not None and (not named or self.facts.active(goat)):
                return
            if self._recorded_since(task, key, goat):
                # What it asked is on file: done by whoever recorded it.
                task.status = TaskStatus.DONE.value
                task.completed_by_id = self.actor_id
                task.completed_at = utcnow()
                self.out.closed.append(task.id)
                return
            self._skip(task, self._why_dropped(task, key, named))
            return
        self.open.pop(name)
        due = task.due_date if task.rejected_at is not None else self._due_on(task, want)
        if task.purchase_batch_id is not None:
            batch = self.facts.batches[task.purchase_batch_id]
            self._write(task, self._step_spec(batch, key, due, (), self._args(task, [want])))
        else:
            self._rewrite_own(task, want, due)

    def _recorded_since(self, task: Task, key: str, goat: int) -> bool:
        """The pregnancy a duty asked somebody to record is recorded."""
        asked = key == RECORD_PREGNANCY_OWNER_KEY or (
            key == SCAN_REVIEW_KEY
            and (task.title_args or {}).get("problem") == ARRIVAL_LATE_PREGNANT
        )
        return asked and self.facts.active(goat) and self.facts.open_pregnancy(goat) is not None

    # -- writing ----------------------------------------------------------
    def _args(
        self, task: Task | None, wants: Sequence[Want], done: Iterable[int] = ()
    ) -> dict[str, object]:
        old = (task.title_args or {}) if task is not None else {}
        raw = old.get("counts_from")
        before = {str(goat) for goat in done}
        counts = (
            {str(goat): str(day) for goat, day in raw.items() if str(goat) in before}
            if isinstance(raw, dict)
            else {}
        )
        args = _merged_args(wants[0].key, wants, counts)
        return {**args, **{name: old[name] for name in _KEPT_ARGS if name in old}}

    def _step_spec(
        self,
        batch: PurchaseBatch,
        key: str,
        due: date,
        goats: Sequence[int],
        args: Mapping[str, object],
    ) -> QuarantineTaskSpec:
        extra = {name: value for name, value in args.items() if name != "some_goats"}
        if key in SHED_KEYS:
            # Not every goat in the shed is still to be treated on it: it names
            # those who are (one left out is named as left out).
            treated = treated_already(args) & set(goats)
            still = set(goats) - treated - left_out_for_good(args)
            if self.facts.present - set(goats) or (treated and still):
                extra["some_goats"] = True
        named = [(goat, self.facts.animals[goat].tag_number) for goat in sorted(goats)]
        return quarantine_step_spec(batch, key, due, animals=named, extra=extra)

    def _write(self, task: Task, spec: QuarantineTaskSpec) -> None:
        said = (task.due_date, task.title, task.title_args)
        if said == (spec["due_date"], spec["title"], spec["title_args"]):
            return
        task.due_date = spec["due_date"]
        task.title = spec["title"]
        task.title_args = spec["title_args"]
        self.out.changed += 1

    def _gone(self, task: Task, key: str) -> dict[str, object]:
        """The goats a sample duty no longer waits for because they left the
        shed, kept on it (IR35)."""
        left = [goat for goat in named_goats(task) if not self._here(task, goat)]
        gone = goats_gone(task, left) if key in SAMPLE_KEYS else []
        return {"gone_ids": gone} if gone else {}

    async def _rewrite_names(
        self, task: Task, key: str, goats: Sequence[int], treated: Collection[int]
    ) -> None:
        batch = self.facts.batches.get(task.purchase_batch_id or 0)
        seen_to = _treated_args(treated, goats)
        if batch is None:
            if seen_to and (task.title_args or {}) != {**(task.title_args or {}), **seen_to}:
                task.title_args = {**(task.title_args or {}), **seen_to}
                self.out.changed += 1
            return
        args = {
            name: value
            for name, value in {
                **(task.title_args or {}),
                **self._gone(task, key),
                **seen_to,
            }.items()
            if name not in ("batch_id", "day", "due_date", "animal_ids", "tags", "left_out_before")
        }
        tags = named_tags(task)
        known = [goat for goat in goats if goat in self.facts.animals]
        if len(known) != len(goats):
            args["tags"] = [tags.get(goat, "") for goat in goats]
        self._write(task, self._step_spec(batch, key, task.due_date, known, args))

    async def _rewrite_step(
        self,
        task: Task,
        key: str,
        wants: Sequence[Want],
        stay: Collection[int],
        due: date,
        treated: Collection[int],
    ) -> None:
        """The batch's duty says these goats, this day and these causes."""
        batch = self.facts.batches[task.purchase_batch_id or 0]
        kept = {want.animal_id for want in wants}
        args = self._args(task, wants, [goat for goat in stay if goat not in kept])
        # One treated on it who is owed her next one on it too is asked again.
        args |= self._gone(task, key) | _treated_args(set(treated) - kept, stay)
        homes = [home for goat in sorted(stay) if (home := self.facts.home_of(goat)) is not None]
        if key in SHED_KEYS and homes and batch.id not in {home.id for home in homes}:
            # Its batch has no goat on it any more: the shed's duty goes on
            # under one that has (the batch link is written once).
            home = self._asking(homes, wants)
            self._skip(task, WARD_STEP_MOVED_SKIP_REASON.format(old=batch.id, new=home.id))
            await self._add_step(home, self._step_spec(home, key, due, sorted(stay), args))
            return
        self._write(task, self._step_spec(batch, key, due, sorted(stay), args))

    def _own_title(self, want: Want, args: Mapping[str, object]) -> str:
        tag = self.facts.animals[want.animal_id or 0].tag_number
        if want.key in SAMPLE_KEYS:
            return twin_title(want, tag)
        return duty_text(want.key, tag, args)[0]

    def _own_args(self, want: Want, due: date, task: Task | None = None) -> dict[str, object]:
        tag = self.facts.animals[want.animal_id or 0].tag_number
        base = twin_args(want, tag) if want.key in SAMPLE_KEYS else {"tag": tag[:TAG_MAX]}
        if want.key in SAMPLE_KEYS:
            causes = list(want.causes)
            args = {**base, "source": causes[0], "sources": causes}
        else:
            args = {**base, **self._args(task, [want])}
        if want.key in FARM_DUTY_KEYS or want.key in TREATMENT_KEYS:
            args["animal_ids"] = [want.animal_id]
        if want.key in TREATMENT_KEYS:
            args["tags"] = [tag]
        return {**args, "due_date": due.isoformat()}

    def _rewrite_own(self, task: Task, want: Want, due: date) -> None:
        args = self._own_args(want, due, task)
        kept = {
            name: value
            for name, value in (task.title_args or {}).items()
            if name in _KEPT_ARGS and name not in args
        }
        args = {**args, **kept}
        title = self._own_title(want, args)
        if (task.due_date, task.title, task.title_args) == (due, title, args):
            return
        task.due_date, task.title, task.title_args = due, title, args
        self.out.changed += 1

    async def _add_step(self, batch: PurchaseBatch, spec: QuarantineTaskSpec) -> None:
        made = await _add_protocol_task(self.db, batch, spec)
        await self.db.flush()
        self.facts.pending.append(made)
        self.out.created.append(made.id)

    # -- what no open duty asks yet -----------------------------------------
    def _asking(self, homes: Sequence[PurchaseBatch], wants: Sequence[Want]) -> PurchaseBatch:
        """The batch a shed duty is linked to: one whose own check asks for
        it, else the first."""
        checks = {
            check.batch_id
            for want in wants
            for cause in want.causes
            if cause.startswith("inspection:")
            and (check := self.facts.inspections.get(int(cause.partition(":")[2]))) is not None
        }
        ordered = sorted(homes, key=lambda home: (home.id not in checks, home.id))
        return ordered[0]

    def _book_day(self, want: Want) -> date:
        if want.on is not None:
            return want.on
        return want.due_from if want.first else max(want.due_from, self.day)

    def _shed_days(self, wants: Iterable[Want]) -> dict[tuple[str, str], date]:
        """The shed is treated together: what its goats are owed by today is one
        duty, of the first of their days."""
        days: dict[tuple[str, str], date] = {}
        for want in wants:
            if want.key in SHED_KEYS and want.due_from <= self.day:
                name = (want.key, want.variant)
                days[name] = min(days.get(name, date.max), self._book_day(want))
        return days

    async def book(self) -> None:
        """Book what no open duty asks. A row of its own waits for whoever
        holds her: it is booked by the next settle then."""
        wants = sorted(
            (
                want
                for want in self.open.values()
                if self.first_tests
                or not (want.args.get("cohort") or want.args.get("first_sample"))
            ),
            key=lambda item: (item.key, item.animal_id or 0),
        )
        shed_days = self._shed_days(wants)
        own: list[Want] = []
        groups: dict[tuple[date, tuple[object, ...]], list[Want]] = defaultdict(list)
        for want in wants:
            due = self._book_day(want)
            goat = want.animal_id
            if goat is None:
                groups[(due, (want.key, want.batch_id))].append(want)
                continue
            if want.key in GOAT_DUTY_KEYS or want.key in FARM_DUTY_KEYS:
                own.append(want)
                continue
            home = self._home(want.key, goat)
            if want.key in SHED_KEYS and self.facts.in_shed(goat):
                if want.due_from <= self.day:
                    due = shed_days[(want.key, want.variant)]
                groups[(due, (want.key, want.variant))].append(want)
                continue
            if home is None:
                own.append(want)
                continue
            apart: tuple[object, ...] = ()
            if want.key in ONE_GOAT_KEYS or want.key in (RESAMPLE_KEY, RESCAN_KEY):
                apart = (goat,)
            elif want.key not in SKIN_KEYS:
                apart = (repr(sorted((name, repr(value)) for name, value in want.args.items())),)
            groups[(due, (want.key, want.variant, home.id, *apart))].append(want)
        for (due, _name), members in groups.items():
            homes = [
                home
                for want in members
                if (
                    home := self.facts.batches.get(want.batch_id or 0)
                    if want.animal_id is None
                    else self.facts.home_of(want.animal_id)
                )
                is not None
            ]
            if not homes:
                own.extend(members)
                continue
            key = members[0].key
            batch = self._asking(homes, members)
            goats = [want.animal_id for want in members if want.animal_id is not None]
            await self._add_step(
                batch, self._step_spec(batch, key, due, goats, self._args(None, members))
            )
        await self._book_own(own)

    async def _book_own(self, wants: Sequence[Want]) -> None:
        linked = {want.animal_id for want in wants if want.key not in FARM_DUTY_KEYS}
        free = await free_goats(
            self.db, self.facts.farm_id, [goat for goat in linked if goat is not None]
        )
        for want in wants:
            goat = want.animal_id
            if goat is None or goat not in self.facts.animals:
                continue
            farm_duty = want.key in FARM_DUTY_KEYS
            if not farm_duty and (goat not in free or not self.facts.active(goat)):
                continue
            sample = want.key in SAMPLE_KEYS
            if not sample and not has_own_text(want.key):
                continue
            due = self._book_day(want)
            args = self._own_args(want, due)
            made = await _add_task(
                self.db,
                self.facts.farm_id,
                self._own_title(want, args),
                due,
                duty_text(want.key, "", args)[1] if not sample else TaskCategory.HEALTH_CHECK,
                animal_id=None if farm_duty else goat,
                title_key=HERD_TEST_SAMPLE_KEY if sample else want.key,
                title_args=args,
            )
            await self.db.flush()
            self.facts.pending.append(made)
            self.out.created.append(made.id)

    async def reconcile(self) -> None:
        for task in self.facts.busy.values():
            self._leave_to_its_holder(task)
        # The first due comes first: two duties that ask the shed the same treatment
        # by now are one, and it keeps the day of the first of them.
        for task in sorted(self.facts.pending, key=lambda item: (item.due_date, item.id)):
            if task.status == TaskStatus.PENDING.value:
                await self.judge(task)
        await self.db.flush()
        await self.book()
        await self.db.flush()

    def _leave_to_its_holder(self, task: Task) -> None:
        """Another request holds this duty: what it asks is settled after it."""
        key = task_ask_key(task) or ""
        if key not in OWNED_KEYS:
            return
        fam = family(key, task.title_args or {})
        goats = set(named_goats(task))
        for name, want in list(self.open.items()):
            same = family(want.key, want.args) == fam
            if same and (key in SHED_KEYS or want.animal_id in goats or want.animal_id is None):
                del self.open[name]


# ---------------------------------------------------------------------------
# The step
# ---------------------------------------------------------------------------
def _live_results(farm_id: int, tests: Collection[str], outcomes: Collection[str]) -> Any:
    """The goats with a live result of one of ``tests`` saying one of ``outcomes``."""
    return (
        select(AnimalTestSample.animal_id)
        .join(
            AnimalTestResult,
            and_(
                AnimalTestResult.farm_id == AnimalTestSample.farm_id,
                AnimalTestResult.sample_id == AnimalTestSample.id,
            ),
        )
        .where(
            AnimalTestSample.farm_id == farm_id,
            AnimalTestSample.animal_id.is_not(None),
            AnimalTestSample.voided_at.is_(None),
            AnimalTestResult.voided_at.is_(None),
            AnimalTestResult.test.in_(sorted(tests)),
            AnimalTestResult.result.in_(sorted(outcomes)),
        )
    )


def _touched_since(farm_id: int, day: date) -> ColumnElement[bool]:
    """A sample taken, voided or resulted in the last weeks: a case, bar or
    pregnancy its write could not reach is written by the next sweep."""
    since = day - timedelta(days=TOUCHED_DAYS)
    at = datetime.combine(since, datetime.min.time())
    return and_(
        AnimalTestSample.farm_id == farm_id,
        or_(
            AnimalTestSample.sampled_on >= since,
            AnimalTestSample.voided_at >= at,
            select(AnimalTestResult.id)
            .where(
                AnimalTestResult.farm_id == farm_id,
                AnimalTestResult.sample_id == AnimalTestSample.id,
                or_(AnimalTestResult.voided_at >= at, AnimalTestResult.recorded_at >= at),
            )
            .correlate(AnimalTestSample)
            .exists(),
        ),
    )


def _open_or_recent_case(farm_id: int, day: date) -> Any:
    return select(BrucellosisInvestigation.animal_id).where(
        BrucellosisInvestigation.farm_id == farm_id,
        BrucellosisInvestigation.voided_at.is_(None),
        or_(
            BrucellosisInvestigation.status == INVESTIGATION_OPEN,
            BrucellosisInvestigation.closed_on >= day - timedelta(days=HORIZON_DAYS),
        ),
    )


def _asked_about(farm_id: int) -> tuple[Any, Any]:
    """The confirmed positives an open report, or the home herd's open test, is
    about: judged however long ago they left, so the duty stays until it is
    done."""

    def named(key: str, items: Any) -> Any:
        return select(cast(items, Integer)).where(
            Task.farm_id == farm_id,
            Task.title_key == key,
            Task.status == TaskStatus.PENDING.value,
        )

    goats = func.jsonb_array_elements_text(Task.title_args["animal_ids"])
    causes = func.jsonb_array_elements_text(Task.title_args["sources"])
    return (
        named(BRUCELLOSIS_DVO_REPORT_KEY, goats),
        named(BRUCELLOSIS_HOME_HERD_TEST_KEY, func.split_part(causes, ":", 2)),
    )


async def _to_judge(
    db: AsyncSession, farm_id: int, day: date, animal_ids: Collection[int], *, sweep: bool
) -> list[Animal]:
    """The goats whose cases and bars are judged again: the caller's; every
    ACTIVE one with a live brucellosis reaction, a positive Johne's result, a
    swollen testicle or a disease bar; those whose samples changed lately; those
    that left with a case open or closed lately, and those an open report or the
    home herd's test is about; and, by a sweep, every one with such a case (one
    a write could not reach)."""
    case = Animal.id.in_(_open_or_recent_case(farm_id, day))
    reacting = _live_results(farm_id, (TEST_RBPT, *CONFIRMATION_TESTS), _REACTIONS)
    johnes = _live_results(farm_id, (TEST_JOHNES_PCR, TEST_JOHNES_ELISA), (POSITIVE,))
    swollen = select(QuarantineFinding.animal_id).where(
        QuarantineFinding.farm_id == farm_id,
        QuarantineFinding.kind == ORCHITIS,
        QuarantineFinding.voided_at.is_(None),
    )
    barred = select(AnimalBreedingBar.animal_id).where(
        AnimalBreedingBar.farm_id == farm_id,
        AnimalBreedingBar.reason.in_(list(DISEASE_BARS)),
        AnimalBreedingBar.voided_at.is_(None),
    )
    touched = select(AnimalTestSample.animal_id).where(
        AnimalTestSample.animal_id.is_not(None), _touched_since(farm_id, day)
    )
    return list(
        (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == farm_id,
                    or_(
                        Animal.id.in_(sorted(set(animal_ids)) or [0]),
                        case if sweep else and_(case, Animal.status != AnimalStatus.ACTIVE.value),
                        *(Animal.id.in_(named) for named in _asked_about(farm_id)),
                        Animal.id.in_(touched),
                        and_(
                            Animal.status == AnimalStatus.ACTIVE.value,
                            or_(
                                Animal.id.in_(reacting),
                                Animal.id.in_(johnes),
                                Animal.id.in_(swollen),
                                Animal.id.in_(barred),
                            ),
                        ),
                    ),
                )
                .order_by(Animal.id)
            )
        ).scalars()
    )


async def _anything_to_settle(db: AsyncSession, farm_id: int, day: date) -> bool:
    """One statement: whether the farm has a goat the settle step reads at
    all (a sweep of any other farm does nothing)."""
    from .home_herd import home_herd_pending
    from .quarantine_facts import bought_untested_clause

    in_shed = exists().where(
        Animal.farm_id == farm_id,
        Animal.status == AnimalStatus.ACTIVE.value,
        Animal.current_bucket == Bucket.QUARANTINE.value,
    )
    owned = exists().where(
        Task.farm_id == farm_id,
        Task.status == TaskStatus.PENDING.value,
        Task.title_key.in_([*sorted(OWNED_KEYS), HERD_TEST_SAMPLE_KEY]),
    )
    untested = exists().where(bought_untested_clause(farm_id, day))
    cases = _open_or_recent_case(farm_id, day).exists()
    johnes = exists().where(
        Animal.farm_id == farm_id,
        Animal.status == AnimalStatus.ACTIVE.value,
        Animal.id.in_(_live_results(farm_id, (TEST_JOHNES_ELISA,), (POSITIVE,))),
    )
    touched = exists().where(_touched_since(farm_id, day))
    return bool(
        (
            await db.execute(
                select(
                    or_(
                        in_shed, owned, untested, cases, johnes, touched, home_herd_pending(farm_id)
                    )
                )
            )
        ).scalar_one()
    )


async def concerns_the_quarantine(
    db: AsyncSession, farm_id: int, animal_ids: Collection[int]
) -> bool:
    """One statement: whether a write about these goats can change what the
    quarantine needs: one was bought, is or was in the shed, or has a duty the
    settle step keeps."""
    ids = sorted(set(animal_ids))
    if not ids:
        return False
    shed = Bucket.QUARANTINE.value
    moved = exists().where(
        BucketMove.farm_id == farm_id,
        BucketMove.animal_id == Animal.id,
        or_(BucketMove.from_bucket == shed, BucketMove.to_bucket == shed),
    )
    kept = exists().where(
        Task.farm_id == farm_id,
        Task.animal_id == Animal.id,
        Task.status == TaskStatus.PENDING.value,
        Task.title_key.in_([*sorted(OWNED_KEYS), HERD_TEST_SAMPLE_KEY]),
    )
    return (
        await db.execute(
            select(Animal.id)
            .where(
                Animal.farm_id == farm_id,
                Animal.id.in_(ids),
                or_(
                    Animal.purchase_batch_id.is_not(None),
                    Animal.current_bucket == shed,
                    moved,
                    kept,
                ),
            )
            .limit(1)
        )
    ).first() is not None


async def asked_goats(
    db: AsyncSession, farm_id: int, animal_ids: Collection[int]
) -> dict[int, tuple[Task, frozenset[int]]]:
    """The open quarantine duties that ask for any of these goats, with which of
    them each asks (its id: the duty, the goats): one treated on it, or left out of
    it, is not asked."""
    wanted = set(animal_ids)
    found: dict[int, tuple[Task, frozenset[int]]] = {}
    for task in (
        await db.execute(
            select(Task)
            .where(
                Task.farm_id == farm_id,
                Task.status == TaskStatus.PENDING.value,
                Task.title_key.like("quarantine\\_%", escape="\\"),
            )
            .order_by(Task.due_date, Task.id)
        )
    ).scalars():
        args = task.title_args or {}
        named = wanted & set(named_goats(task)) - treated_already(args) - left_out_for_good(args)
        if named:
            found[task.id] = (task, frozenset(named))
    return found


async def settle_for(
    db: AsyncSession,
    farm: Farm,
    animal_ids: Collection[int],
    *,
    day: date,
    actor_id: int | None = None,
) -> Settled:
    """``settle_quarantine`` after a write about these goats, when it concerns
    the quarantine at all (every route outside it calls this)."""
    await db.flush()
    if not await concerns_the_quarantine(db, farm.id, animal_ids):
        return Settled()
    return await settle_quarantine(db, farm.id, day=day, actor_id=actor_id, animal_ids=animal_ids)


async def _batches_to_plan(
    db: AsyncSession, farm_id: int, animal_ids: Collection[int]
) -> list[PurchaseBatch]:
    """The batches in the shed, and every batch bought the same day as one of
    the caller's goats' (a batch that emptied keeps its goats' worm counts in
    the group's story, services/quarantine_counts), in id order."""
    days = (
        select(PurchaseBatch.date)
        .join(
            Animal,
            and_(
                Animal.farm_id == PurchaseBatch.farm_id,
                Animal.purchase_batch_id == PurchaseBatch.id,
            ),
        )
        .where(PurchaseBatch.farm_id == farm_id, Animal.id.in_(sorted(set(animal_ids)) or [0]))
    )
    return list(
        (
            await db.execute(
                select(PurchaseBatch)
                .where(
                    PurchaseBatch.farm_id == farm_id,
                    or_(_batch_in_the_shed(), PurchaseBatch.date.in_(days)),
                )
                .order_by(PurchaseBatch.id)
            )
        ).scalars()
    )


async def _held_elsewhere(db: AsyncSession, farm_id: int, batch_ids: Collection[int]) -> set[int]:
    """The batches with a duty the plan would write that another request holds:
    the Done of a scheduled step holds its own row and no ward. Every other row
    is held from here on."""
    from .quarantine_counts import COUNT_ASK_KEYS
    from .quarantine_drench_chains import CHAIN_KEYS

    where = (
        Task.farm_id == farm_id,
        Task.purchase_batch_id.in_(sorted(batch_ids) or [0]),
        or_(
            Task.status == TaskStatus.PENDING.value,
            Task.title_key.in_(sorted(CHAIN_KEYS | COUNT_ASK_KEYS)),
        ),
    )
    mine = set(
        (
            await db.execute(
                select(Task.id).where(*where).order_by(Task.id).with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    return {
        int(batch_id)
        for task_id, batch_id in (
            await db.execute(select(Task.id, Task.purchase_batch_id).where(*where))
        ).all()
        if task_id not in mine
    }


async def plan_batches(
    db: AsyncSession,
    farm_id: int,
    day: date,
    animal_ids: Collection[int],
    out: Settled,
    *,
    doses: bool = True,
) -> int:
    """The drenches, worm counts and missed doses of each batch, in id order
    (services/quarantine_plan). A batch with a goat or a duty another request
    holds is planned by the next settle; only the release (not ``doses``)
    waits, for a step's Done that waits for nobody itself. Returns how many
    goats' meat-only bars it changed."""
    from .quarantine_plan import PlanResult, ensure_catch_ups, settle_derived_steps

    batches = await _batches_to_plan(db, farm_id, animal_ids)
    held = await _held_elsewhere(db, farm_id, [batch.id for batch in batches]) if doses else set()
    goats: dict[int, set[int]] = defaultdict(set)
    for animal_id, batch_id in (
        await db.execute(
            select(Animal.id, Animal.purchase_batch_id).where(
                Animal.farm_id == farm_id,
                Animal.purchase_batch_id.in_([batch.id for batch in batches] or [0]),
                Animal.status == AnimalStatus.ACTIVE.value,
            )
        )
    ).all():
        goats[int(batch_id)].add(int(animal_id))
    free = await free_goats(db, farm_id, [goat for own in goats.values() for goat in own])
    barred = 0
    for batch in batches:
        if goats[batch.id] - free or batch.id in held:
            continue
        before = await _pending_ids(db, batch)
        if doses:
            planned = await ensure_catch_ups(db, batch, business_day=day)
        else:
            derived = await settle_derived_steps(db, batch, day)
            planned = PlanResult(
                {}, settled=derived.steps, changed=derived.changed, barred=derived.barred
            )
        out.changed += planned.changed
        barred += planned.barred
        after = await _pending_ids(db, batch)
        out.created.extend(sorted(after - before))
        out.closed.extend(sorted(before - after))
        out.created.extend(item for item in planned.vet_duties if item not in out.created)
    return barred


async def _pending_ids(db: AsyncSession, batch: PurchaseBatch) -> set[int]:
    return set(
        (
            await db.execute(
                select(Task.id).where(
                    Task.farm_id == batch.farm_id,
                    Task.purchase_batch_id == batch.id,
                    Task.status == TaskStatus.PENDING.value,
                )
            )
        ).scalars()
    )


async def _settle_goats(
    db: AsyncSession,
    farm: Farm,
    day: date,
    animal_ids: Collection[int],
    out: Settled,
    actor_id: int | None,
    *,
    sweep: bool,
    first_tests: bool,
) -> None:
    """The cases, bars and pregnancies of the goats judged again, then every
    duty their evidence asks."""
    from .home_herd import load_home_herd, settle_home_herd
    from .quarantine_pregnancy import pregnancy_wants, settle_pregnancies
    from .rebreed import settle_rebreeds
    from .shed_retreat import settle_shed_retreats

    judged = await _to_judge(db, farm.id, day, animal_ids, sweep=sweep)
    episodes, changed = await settle_cases(db, farm.id, judged, actor_id)
    samples, _said = await load_samples(db, farm.id, [goat.id for goat in judged], ())
    changed |= await settle_disease_bars(
        db,
        farm.id,
        judged,
        episodes=episodes,
        samples=samples,
        actor_id=actor_id,
        every_kid=sweep,
    )
    scanned = [
        goat
        for goat in judged
        if goat.sex == "F"
        and (
            goat.id in animal_ids
            or any(row.kind == PREGNANCY_SCAN for row in samples.get(goat.id, ()))
        )
    ]
    changed |= await settle_pregnancies(db, farm, scanned, day=day, actor_id=actor_id)
    out.goats |= changed
    out.changed += len(changed)
    herd = await load_home_herd(db, farm.id, episodes, day, farm.timezone)
    facts = await load_facts(
        db,
        farm.id,
        day=day,
        timezone_name=farm.timezone,
        # A herd goat's own sample duty carries decisions too (its ``ask_key``).
        goat_keys=sorted(
            ((SAMPLE_KEYS | TREATMENT_KEYS | GOAT_DUTY_KEYS) - SHED_KEYS) | {HERD_TEST_SAMPLE_KEY}
        ),
        shed_keys=sorted(SHED_KEYS | {FOOTBATH_KEY}),
        farm_keys=sorted(FARM_DUTY_KEYS),
        form_keys=[DUNG_SAMPLE_KEY, VET_VISIT_KEY],
        animal_ids={*animal_ids, *herd.named},
    )
    decided = read_decisions(facts)
    positives = [
        goat for goat in facts.animals if johnes_state(facts.rows(goat)).positive is not None
    ]
    wants = all_wants(
        facts,
        decided,
        episodes=episodes,
        source_goats=await same_flock_goats(db, farm.id, positives),
        more=[*await pregnancy_wants(db, facts), *herd.wants(facts)],
    )
    board = _Board(db, facts, wants, out, sweep=sweep, actor_id=actor_id, first_tests=first_tests)
    await board.reconcile()
    await settle_shed_retreats(db, facts, decided, out, sweep=sweep)
    await settle_home_herd(db, herd, facts, wants, out, sweep=sweep)
    await settle_rebreeds(db, farm.id, day=day, animal_ids={*facts.animals, *animal_ids}, out=out)


async def settle_quarantine(
    db: AsyncSession,
    farm_id: int,
    *,
    day: date,
    actor_id: int | None = None,
    animal_ids: Collection[int] = (),
    sweep: bool = False,
    plan: Plan = "DOSES",
) -> Settled:
    """Make the farm's quarantine duties say exactly what its goats still need
    on ``day`` (see the module docstring). ``animal_ids``: the goats the caller
    wrote about, wherever they are now; ``sweep``: the cadence, which never
    waits for another request; ``plan``: how far each batch is planned
    (``Plan``)."""
    out = Settled()
    farm = await db.get(Farm, farm_id)
    if farm is None:
        return out
    await db.flush()
    if sweep:
        if not await _anything_to_settle(db, farm_id, day):
            return out
        if not await try_lock_quarantine(db, farm_id):
            return out
    else:
        await lock_quarantine(db, farm_id)
    first_tests = plan != "DERIVED"
    ids = set(animal_ids)
    await _settle_goats(db, farm, day, ids, out, actor_id, sweep=sweep, first_tests=first_tests)
    if plan != "NOTHING" and await plan_batches(db, farm_id, day, ids, out, doses=plan == "DOSES"):
        # A count made a goat meat only, or gave her back: the tests asked of
        # her go, or come back, with it.
        await _settle_goats(db, farm, day, ids, out, actor_id, sweep=sweep, first_tests=first_tests)
        undone = set(out.created) & set(out.closed)
        out.created = [task_id for task_id in out.created if task_id not in undone]
        out.closed = [task_id for task_id in out.closed if task_id not in undone]
    await db.flush()
    return out


__all__ = [
    "ANSWERED_NOTE",
    "JOHNES_GONE_SKIP_REASON",
    "NOT_ASKED_SKIP_REASONS",
    "NOT_NEEDED_SKIP_REASON",
    "PCR_READ_SKIP_REASON",
    "Decisions",
    "Episode",
    "Settled",
    "concerns_the_quarantine",
    "plan_batches",
    "settle_for",
    "settle_quarantine",
]
