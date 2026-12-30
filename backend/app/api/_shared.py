"""Out-builders and visibility helpers shared by the API routers.

These lived as near-verbatim private copies in `tasks.py` / `dashboard.py` /
`breeding.py` and were imported across routers (`kidding.py`, `health.py`).
This module is the single source of truth; names are public-style because the
routers share them.
"""

import re
from collections.abc import Iterable, Sequence, Set
from dataclasses import dataclass
from datetime import date, datetime
from typing import cast
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..models import (
    BREEDING_READY_BUCKETS,
    Animal,
    AnimalStatus,
    BreedingOutcome,
    BreedingRecord,
    Bucket,
    BucketMove,
    Farm,
    FarmMembership,
    KiddingRecord,
    QuarantineReleaseDisplay,
    Sex,
    Task,
    TaskCategory,
    TaskStatus,
    User,
    WeightRecord,
)
from ..models.species import GOAT_PROFILE
from ..permissions import TASKS_VIEW_ALL
from ..schemas.animals import AnimalOut, BucketStr
from ..schemas.breeding import (
    BreedingMethodStr,
    BreedingOutcomeStr,
    BreedingRecordOut,
    PregnancyConfirmedByStr,
    PregnancyLossCauseWithSystem,
    ServiceOriginStr,
)
from ..schemas.health import HealthEventOut, HealthEventProductOut
from ..schemas.tasks import TaskOut
from ..services.cadence import ECTOPARASITE_CHECK_ROUND_KEY, ectoparasite_check_display
from ..services.medicines import event_products
from ..services.quarantine_arrival import ARRIVAL_KEY, FINDING_VET_KEY
from ..services.quarantine_treatments import treatment_record_link
from ..services.quarantine_wants import EVIDENCE_ONLY_PROBLEMS
from ..services.tasks import pending_release_displays, release_duty_display
from ..services.test_results import (
    FEVER_VET_KEY,
    HERD_TEST_SAMPLE_KEY,
    KID_SCOURS_VET_KEY,
    RECORD_PREGNANCY_OWNER_KEY,
    SAMPLE_FORM_KEYS,
    SCAN_REVIEW_KEY,
    SCHEDULED_SAMPLE_KEYS,
    TREATMENT_STEP_SUBSTANCES,
)
from ..services.tick_checks import (
    FORM_LINKED_TITLE_KEYS,
    TICK_RECHECK_KEY,
    TICK_RETREAT_KEY,
    farm_tick_drug_for,
)
from ..utils import DEFAULT_BUSINESS_TIMEZONE, business_date, today

# Display enrichment needs these loaded up front — async forbids lazy loads.
TASK_LOADS = (
    selectinload(Task.assigned_role),
    selectinload(Task.assigned_user),
    selectinload(Task.animal),
)

# SMS bodies interpolate worker-enterable free text (tag numbers, disease targets, finding labels).
# IdentifierText already strips control characters and bounds length, but a URL smuggled into a tag
# ("verify at http://x") passes identifier validation. Neutralize URL-like tokens before sending
# SMS messages. Match two shapes: an explicit scheme or www. prefix, and
# bare scheme-less domains whose final label looks like a TLD (2+ letters — digits excluded, so "3.5
# kg", "v1.2" and dates are plain text; a path/port tail rides along with its domain).
_SMS_EXPLICIT_URL_RE = re.compile(r"(?i:(?:https?://|www\.)\S+)")
_SMS_BARE_DOMAIN_RE = re.compile(
    r"(?<![\w.-])"  # the match must be the whole token, not a fragment of one
    r"(?:[\w-]+\.)+"
    r"[^\W\d_]{2,}"
    r"(?:[:/]\S*)?"
)


def sms_safe_text(value: str | None) -> str:
    """Free text made safe to interpolate into a notification SMS body.

    Strips anything resembling a URL — ``http(s)://…``, ``www.…``, bare
    ``domain.tld`` forms with an optional ``/path`` or ``:port`` tail — and
    collapses the whitespace the removal leaves behind. Plain text passes
    through byte-identical; an input that was nothing but a URL collapses to
    ``""`` so callers' own fallbacks apply. Conservative by design: a dotted
    prose run with a letter-only final label ("foot.and.mouth") is
    indistinguishable from a domain and is neutralized too — a cosmetic cost
    on the alert's own channel, never a correctness one.
    """
    text = (value or "").strip()
    if not text:
        return ""
    text = _SMS_EXPLICIT_URL_RE.sub(" ", text)
    text = _SMS_BARE_DOMAIN_RE.sub(" ", text)
    return " ".join(text.split())


# The exit narrative (status_notes) is the free text typed with a sale, death
# or cull, plus the server's advisories ("sold below the 24–28 kg market
# window", "Neonatal mortality recorded"). It restates in prose what the
# structured masks in animal_out withhold, so it is read with the exit it
# describes (security-06): a death's story is clinical, a sale's is commercial
# (price, buyer, cash) and a cull's mixes the clinical reason with the price.
# Any other status needs health.view, like the animal's own notes.
_STATUS_NOTES_AUDIENCE: dict[str, frozenset[str]] = {
    AnimalStatus.DEAD.value: frozenset({"health.view"}),
    AnimalStatus.SOLD.value: frozenset({"finance.view"}),
    AnimalStatus.CULLED.value: frozenset({"health.view", "finance.view"}),
}
_STATUS_NOTES_DEFAULT_AUDIENCE = frozenset({"health.view"})


@dataclass(frozen=True)
class AnimalComputedFacts:
    """Bounded SQL-derived facts for read-heavy animal views."""

    latest_weight_kg: float | None
    days_in_current_bucket: int
    is_currently_pregnant: bool


async def animal_computed_facts(
    db: AsyncSession,
    animals: list[Animal],
    reference_date: date,
    timezone_name: str,
) -> dict[int, AnimalComputedFacts]:
    """Load summary facts for any bounded animal page in three bounded queries.

    ``AnimalOut`` historically derived these values by hydrating every lifetime
    weight, bucket move, and breeding row for every animal in a response.  The
    DISTINCT ON queries below fetch only the latest relevant row per animal;
    pregnancy is represented by a set of matching doe ids.
    """
    if not animals:
        return {}
    animal_ids = [animal.id for animal in animals]

    weight_rows = await db.execute(
        select(WeightRecord.animal_id, WeightRecord.weight_kg)
        .where(
            WeightRecord.animal_id.in_(animal_ids),
            WeightRecord.date <= reference_date,
        )
        .distinct(WeightRecord.animal_id)
        .order_by(
            WeightRecord.animal_id,
            WeightRecord.date.desc(),
            WeightRecord.id.desc(),
        )
    )
    latest_weights = {animal_id: float(weight) for animal_id, weight in weight_rows.all()}

    move_rows = await db.execute(
        select(BucketMove.animal_id, BucketMove.effective_date)
        .where(BucketMove.animal_id.in_(animal_ids))
        .distinct(BucketMove.animal_id)
        .order_by(
            BucketMove.animal_id,
            BucketMove.moved_at.desc(),
            BucketMove.id.desc(),
        )
    )
    # Identity comprehension over Row-typed pairs: mypy's stubs accept this
    # where dict(RowSequence) does not (ruff C416 agrees to disagree).
    latest_moves: dict[int, date] = {  # noqa: C416 — Row-typed rows need the comprehension for mypy's stubs
        animal_id: effective_date for animal_id, effective_date in move_rows.all()
    }

    pregnancy_rows = await db.execute(
        select(BreedingRecord.doe_id)
        .outerjoin(KiddingRecord, KiddingRecord.breeding_record_id == BreedingRecord.id)
        .where(
            BreedingRecord.doe_id.in_(animal_ids),
            BreedingRecord.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value,
            KiddingRecord.id.is_(None),
        )
        .distinct()
    )
    pregnant_ids = set(pregnancy_rows.scalars())

    facts: dict[int, AnimalComputedFacts] = {}
    for animal in animals:
        latest_weight = latest_weights.get(animal.id)
        if latest_weight is None:
            dob = animal.date_of_birth or animal.estimated_dob
            latest_weight = (
                animal.birth_weight
                if animal.birth_weight is not None and (dob is None or dob <= reference_date)
                else None
            )
        bucket_reference: datetime | date | None = latest_moves.get(animal.id) or animal.created_at
        if isinstance(bucket_reference, datetime):
            bucket_start = business_date(bucket_reference, timezone_name)
        elif isinstance(bucket_reference, date):
            bucket_start = bucket_reference
        else:
            bucket_start = reference_date
        facts[animal.id] = AnimalComputedFacts(
            latest_weight_kg=latest_weight,
            days_in_current_bucket=max((reference_date - bucket_start).days, 0),
            is_currently_pregnant=animal.id in pregnant_ids,
        )
    return facts


def animal_out(
    animal: Animal,
    reference_date: date,
    timezone_name: str = DEFAULT_BUSINESS_TIMEZONE,
    *,
    permissions: Set[str],
    computed: AnimalComputedFacts | None = None,
) -> AnimalOut:
    """Serialize an animal using the caller's effective farm permissions.

    The model properties retain a sensible India-default for pure/domain use,
    but an API response has an explicit farm context and must not leak that
    default into farms configured in another timezone.  Permission input is
    mandatory and keyword-only: a new AnimalOut call site cannot silently
    bypass field-level authorization by relying on an owner/full-data default.
    """
    # ``from_attributes`` would read the ORM model's computed @properties
    # before we can overlay bounded SQL facts. Those descriptors traverse lazy
    # history relationships and can trigger MissingGreenlet in async requests.
    computed_field_names = {
        "age_months",
        "latest_weight_kg",
        "is_breeding_ready",
        "is_currently_pregnant",
        "days_in_current_bucket",
    }
    values: dict[str, object] = {
        field_name: getattr(animal, field_name)
        for field_name in AnimalOut.model_fields
        if field_name not in computed_field_names
    }
    age_months = animal.age_months_on(reference_date)
    profile = GOAT_PROFILE
    if computed is None:
        latest_weight_kg = animal.latest_weight_kg_on(reference_date)
        days_in_current_bucket = animal.days_in_current_bucket_on(reference_date, timezone_name)
        is_currently_pregnant = animal.is_currently_pregnant
        is_breeding_ready = animal.is_breeding_ready_on(reference_date)
    else:
        latest_weight_kg = computed.latest_weight_kg
        days_in_current_bucket = computed.days_in_current_bucket
        is_currently_pregnant = computed.is_currently_pregnant
        is_breeding_ready = bool(
            animal.sex == Sex.F.value
            and animal.status == AnimalStatus.ACTIVE.value
            and not animal.movement_restricted
            and not animal.suspected_scheduled_disease
            and animal.current_bucket in {bucket.value for bucket in BREEDING_READY_BUCKETS}
            and age_months is not None
            and age_months >= profile.min_breeding_age_months
            and computed.latest_weight_kg is not None
            and computed.latest_weight_kg >= profile.min_breeding_weight_kg
            and not computed.is_currently_pregnant
        )
    values.update(
        age_months=age_months,
        latest_weight_kg=latest_weight_kg,
        days_in_current_bucket=days_in_current_bucket,
        is_currently_pregnant=is_currently_pregnant,
        is_breeding_ready=is_breeding_ready,
    )
    out = AnimalOut.model_validate(values)

    if not ({"finance.view", "purchases.view"} & permissions):
        out.purchase_price = None
    if "finance.view" not in permissions:
        out.sale_price = None
        # Buyer identity is a commercial fact of the sale, priced like the
        # rest of the sale economics.
        out.buyer_name = None
    if "purchases.view" not in permissions:
        # Supplier identity and acquisition timing belong to procurement,
        # independently of permission to see aggregate financial values.
        out.purchase_date = None
        out.seller_name = None
    if "breeding.view" not in permissions:
        out.cull_candidate = False
        out.is_breeding_ready = False
        out.is_currently_pregnant = False
    if "health.view" not in permissions:
        # Expose the effective operational hold, not just its persisted
        # general-restriction half: move guards also block a scheduled-disease
        # suspicion.  The mover can act safely without learning why.
        out.movement_restricted = bool(
            animal.movement_restricted or animal.suspected_scheduled_disease
        )
        out.restriction_reason = None
        out.suspected_scheduled_disease = False
        out.suspected_disease = None
        out.authority_notified_at = None
        out.restriction_cleared_at = None
        out.restriction_cleared_by_id = None
        out.restriction_clearance_reference = None
        # The episode counter is clinical history too: a non-zero value
        # discloses that scheduled-disease holds were opened (and how many),
        # even long after clearance. Its only legitimate use is the
        # clear-restriction optimistic-concurrency token, and that whole flow
        # requires health permissions — so fail closed alongside the rest.
        out.restriction_version = 0
        out.mortality_cause = None
        out.mortality_cause_code = None
        out.disposal_method = None
        out.necropsy_done = False
        out.necropsy_findings = None
        out.mortality_reported_at = None
        # Free text has no enforceable domain classification and commonly
        # carries clinical or commercial narrative; fail closed.
        out.notes = None
    # The exit narrative goes to the exit's audience (_STATUS_NOTES_AUDIENCE).
    # tests/test_animal_field_classification.py lists every AnimalOut field as
    # visible to every animals.view holder or masked in this function, so a
    # new field fails CI until it is classified there (and, if masked, here).
    exit_audience = _STATUS_NOTES_AUDIENCE.get(animal.status, _STATUS_NOTES_DEFAULT_AUDIENCE)
    if not exit_audience.issubset(permissions):
        out.status_notes = None
    return out


# The categories whose completion means recording clinical/reproductive data —
# the exact mapping ``task_action_url`` below builds form links for. Every
# auto-generated duty in one of these categories must close through its
# linked form, whether or not its linkage columns are populated: the generators
# that create them always populate the linkage, so a linkage-less row is legacy
# or out-of-process damage, and completing it bare would record zero data.
FORM_LINKED_TASK_CATEGORIES = frozenset(
    {
        TaskCategory.ULTRASOUND.value,
        TaskCategory.KIDDING_DUE.value,
        TaskCategory.VACCINE.value,
        TaskCategory.DEWORMING.value,
    }
)


def task_requires_form(task: Task) -> bool:
    """The duty closes only through its record form (duties-05).

    POST /api/tasks/{id}/complete refuses a bare completion of exactly these
    duties, and ``task_out`` publishes this same answer as
    ``TaskOut.requires_form``, so a client never offers a Done the server is
    certain to refuse (the tablet used to, and offline it even said "Saved"
    while no health record or withdrawal date was written). The
    linkage-derived half (a form link exists) covers every well-formed row;
    the category half covers a generated row that lost its link.
    medicine-fu-01: a tick recheck duty (title_key tick_recheck) closes only
    through its tick-check page, even a row that lost its check's id.
    """
    return (
        task_action_url(task) is not None
        or (task.auto_generated and task.category in FORM_LINKED_TASK_CATEGORIES)
        or task.title_key in FORM_LINKED_TITLE_KEYS
    )


def task_action_url(task: Task) -> str | None:
    """Frontend path of the form that closes this duty, when completing it
    means recording data (v1's task_action_url, paths unchanged)."""
    if task.category == TaskCategory.ULTRASOUND.value and task.breeding_record_id:
        return f"/breeding/{task.breeding_record_id}/ultrasound"
    if task.category == TaskCategory.KIDDING_DUE.value and task.breeding_record_id:
        return f"/kidding/new?breeding_id={task.breeding_record_id}"
    if task.category in (TaskCategory.VACCINE.value, TaskCategory.DEWORMING.value):
        # Animal/batch duties deep-link with their target pre-filled; a
        # herd-level cadence round carries no target, but its only sanctioned
        # close path is still the health-event form (a bucket/batch-scoped
        # round event) — a bare-button complete is 409-blocked — so link the
        # form with the task alone and let the operator pick the scope.
        params = f"task_id={task.id}"
        if task.animal_id:
            params += f"&animal_id={task.animal_id}"
        if task.purchase_batch_id:
            params += f"&purchase_batch_id={task.purchase_batch_id}"
        return f"/health/new?{params}"
    if task.category == TaskCategory.SPRAYING.value and task.title_key == TICK_RECHECK_KEY:
        # medicine-fu-01: the tick recheck's page (its marked goats' recount).
        check_id = (task.title_args or {}).get("check_id")
        if isinstance(check_id, int) and not isinstance(check_id, bool):
            return f"/health/tick-checks/{check_id}"
    # quarantine-v2 round B: a sample duty a result or a missed sample asked
    # for closes only through the samples form; a finding's vet duty closes
    # when the vet clears the goat's findings on the batch page. (The
    # scheduled day-1, day-18 and day-30 steps keep their Done in round B:
    # round C makes them form-only with the test conversion; they link their
    # form through treatment_record_url.)
    if task.title_key in ROUND_B_FORM_ONLY_KEYS:
        return f"/health/samples?task_id={task.id}"
    if task.title_key == FINDING_VET_KEY:
        return _batch_page_url(task)
    if (
        task.title_key == SCAN_REVIEW_KEY
        and (task.title_args or {}).get("problem") in EVIDENCE_ONLY_PROBLEMS
    ):
        # Repair 5 (IR39, IR40): only a recorded stage, a confirmed scan or the
        # vet's cleared look ends these two, never a Done.
        return _batch_page_url(task) or f"/animals/{task.animal_id}"
    return None


def _batch_page_url(task: Task) -> str | None:
    """The quarantine batch page opened on the duty's goat."""
    batch_id = (task.title_args or {}).get("batch_id")
    if isinstance(batch_id, int) and not isinstance(batch_id, bool):
        # Its goat's row opens on the page.
        named = f"&goat={task.animal_id}" if task.animal_id is not None else ""
        return f"/health/quarantine/{batch_id}?task_id={task.id}{named}"
    return None


# quarantine-v2 round B (see task_action_url).
ROUND_B_FORM_ONLY_KEYS: frozenset[str] = (SAMPLE_FORM_KEYS - SCHEDULED_SAMPLE_KEYS) | {
    HERD_TEST_SAMPLE_KEY
}


# medicine-register (register CAL-BAKRID B: "Every injection or drench is
# recorded with its product name so the tablet can set the 'do not sell
# before' date"): the duties whose work may treat a goat with no record form
# of their own. Each links the health record form with its type preset; the
# duty still closes with Done (requires_form is unchanged).
ANTI_COCCIDIAL_PROGRAMME = "Anti-coccidial drench"
_TREATMENT_DUTY_TYPES: dict[tuple[str, str | None], str] = {
    (TaskCategory.FAMACHA.value, None): "DEWORMING",
    (TaskCategory.SPRAYING.value, None): "TREATMENT",
    (TaskCategory.HEALTH_CHECK.value, "kid_coccidiosis_check"): "TREATMENT",
    (TaskCategory.HEALTH_CHECK.value, "kid_weaning_parasite_check"): "DEWORMING",
    (TaskCategory.QUARANTINE.value, "quarantine_liver_tonic"): "VITAMIN",
    # herd-round-deferrals-and-spacing (R9): the vet's look at a goat that
    # failed the vaccination fitness check twice opens her own record: a
    # drench for an eyelid, jaw or thinness streak, else a treatment.
    (TaskCategory.HEALTH_CHECK.value, "vaccine_fitness_vet_review"): "TREATMENT",
}
_DRENCH_STREAK_SIGNS: frozenset[str] = frozenset({"FAMACHA_4_5", "BOTTLE_JAW", "BCS_UNDER_2"})


def task_treatment_record_url(task: Task) -> str | None:
    """The 'Record a treatment' link of a PENDING duty that treats without a
    record form: the FAMACHA rounds (a drench), the external-parasite checks
    (a treatment), the day-28 coccidiosis litter check (a treatment linked to
    the anti-coccidial programme), the weaning parasite check (a drench) and
    the quarantine liver-tonic and AD3E duty (a vitamin, for its batch).
    None for any other duty. quarantine-v2 adds its own keys here.
    medicine-fu-01: never on a duty that closes through its own form (a tick
    recheck is a SPRAYING duty, but its page records the recount, not a
    treatment)."""
    if (
        task.title_key in SCHEDULED_SAMPLE_KEYS
        and task.purchase_batch_id is not None
        and task.status in (TaskStatus.DONE.value, TaskStatus.VERIFIED.value)
    ):
        # Repair 5 (IR38): a finished sample step still opens its samples: the
        # laboratory answers days later.
        return f"/health/samples?task_id={task.id}"
    if task.status != TaskStatus.PENDING.value or task_requires_form(task):
        return None
    # quarantine-v2 round B: the scheduled form steps link their form (their
    # Done stays in round B), and the treatment steps their treatment record.
    if task.title_key == ARRIVAL_KEY and task.purchase_batch_id is not None:
        return f"/health/quarantine/{task.purchase_batch_id}/arrival?task_id={task.id}"
    if task.title_key in SCHEDULED_SAMPLE_KEYS and task.purchase_batch_id is not None:
        return f"/health/samples?task_id={task.id}"
    if task.title_key in TREATMENT_STEP_SUBSTANCES:
        return treatment_record_link(task)
    if task.title_key in (KID_SCOURS_VET_KEY, FEVER_VET_KEY, SCAN_REVIEW_KEY):
        return _batch_page_url(task)
    if task.title_key == RECORD_PREGNANCY_OWNER_KEY and task.animal_id is not None:
        return f"/breeding?record_pregnancy={task.animal_id}"
    record_type = _TREATMENT_DUTY_TYPES.get((task.category, None)) or _TREATMENT_DUTY_TYPES.get(
        (task.category, task.title_key)
    )
    if record_type is None:
        return None
    if task.title_key == "vaccine_fitness_vet_review":
        signs = (task.title_args or {}).get("signs")
        if (
            isinstance(signs, list)
            and signs
            and all(isinstance(sign, str) for sign in signs)
            and set(signs) <= _DRENCH_STREAK_SIGNS
        ):
            record_type = "DEWORMING"
    params = f"create=1&type={record_type}"
    args = task.title_args or {}
    if task.title_key == TICK_RETREAT_KEY and args.get("left_out") and not args.get("released"):
        # quarantine-v2 round B, repair 7: somebody left a goat of that pen out of
        # the treatment that failed. The form lists the duty's own goats, and says
        # who stays out and why.
        pen = args.get("bucket") or Bucket.QUARANTINE.value
        params += f"&bucket={quote(str(pen))}&duty={task.id}"
    if task.title_key == "kid_coccidiosis_check":
        params += f"&programme={quote(ANTI_COCCIDIAL_PROGRAMME)}"
    if task.category == TaskCategory.QUARANTINE.value and task.purchase_batch_id:
        params += f"&purchase_batch_id={task.purchase_batch_id}"
    if task.title_key == "vaccine_fitness_vet_review" and task.animal_id is not None:
        params += f"&animal_id={task.animal_id}"
    return f"/health/new?{params}"


def unique_constraint_name(exc: IntegrityError) -> str | None:
    """Recover a PostgreSQL unique-constraint name through asyncpg's wrapper."""
    current: BaseException | None = exc
    seen: set[int] = set()
    # SQLAlchemy's asyncpg adapter wraps native asyncpg exceptions one level
    # deeper than ordinary driver errors. Walk a small, explicitly bounded
    # chain: trigger-raised UniqueViolationError carries ``constraint_name``
    # only on that native cause and its message need not name the constraint.
    for _ in range(5):
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        name = getattr(current, "constraint_name", None)
        if isinstance(name, str):
            return name
        match = re.search(r'violates unique constraint "([^"]+)"', str(current))
        if match:
            return match.group(1)
        nested = getattr(current, "orig", None) or current.__cause__ or current.__context__
        current = nested if isinstance(nested, BaseException) else None
    return None


def assignee_label(user: User | None) -> str | None:
    """Non-identifying operational name for a task's assignee.

    ``User.display_name`` falls back to the login email for a worker created
    without a name, but task rows travel much further than the roster: the
    awaiting-verification queue is farm-wide for any ``tasks.verify`` holder,
    while the roster that legitimately carries emails is behind ``team.manage``.
    Duties therefore name the worker, never their email address.
    """
    if user is None:
        return None
    if user.deleted_at is not None:
        return user.display_name  # already the "Deleted account" tombstone label
    return user.name or f"Worker #{user.id}"


async def release_displays(
    db: AsyncSession, farm: Farm, tasks: Iterable[Task]
) -> dict[int, QuarantineReleaseDisplay]:
    """The read-time pens of every PENDING day-45 release duty among
    ``tasks`` (animals-fu-01), in one batched read; pass each to task_out."""
    return await pending_release_displays(db, farm.id, tasks, today(farm.timezone))


async def display_tick_drug(db: AsyncSession, farm: Farm, tasks: Iterable[Task]) -> str | None:
    """The farm's tick drug when a PENDING external-parasite check is among
    ``tasks`` (medicine-fu-01: its title names the current drug), read once
    for the page; None otherwise, reading nothing."""
    if not any(
        task.title_key == ECTOPARASITE_CHECK_ROUND_KEY and task.status == TaskStatus.PENDING.value
        for task in tasks
    ):
        return None
    return await farm_tick_drug_for(db, farm.id)


def task_out(
    task: Task,
    release: QuarantineReleaseDisplay | None = None,
    tick_drug: str | None = None,
) -> TaskOut:
    """Out model + display enrichment. Callers must have loaded the
    assigned_role / assigned_user / animal relationships (TASK_LOADS), and
    pass a PENDING release duty's ``release`` display (release_displays) for
    it to name its pens (services.tasks.release_duty_display), and the farm's
    tick drug (display_tick_drug) for a PENDING external-parasite check to
    name it (services.cadence.ectoparasite_check_display)."""
    out = TaskOut.model_validate(task)
    out.title, out.title_args = release_duty_display(task, release)
    shown = ectoparasite_check_display(task, tick_drug)
    if shown is not None:
        out.title, out.title_args = shown
    out.assigned_role_name = task.assigned_role.name if task.assigned_role else None
    out.assigned_user_name = assignee_label(task.assigned_user)
    out.animal_tag = task.animal.tag_number if task.animal else None
    out.needs_verification = task.needs_verification
    out.action_url = task_action_url(task)
    out.requires_form = task_requires_form(task)
    out.treatment_record_url = task_treatment_record_url(task)
    return out


async def tasks_out(db: AsyncSession, farm: Farm, tasks: Sequence[Task]) -> list[TaskOut]:
    """task_out for a page of duties, their release pens read in one batch
    and the farm's tick drug once when a PENDING external-parasite check is
    on the page."""
    displays = await release_displays(db, farm, tasks)
    tick_drug = await display_tick_drug(db, farm, tasks)
    return [task_out(task, displays.get(task.id), tick_drug) for task in tasks]


def breeding_out(br: BreedingRecord) -> BreedingRecordOut:
    """Response model for a record whose doe/buck/kidding_record were
    eager-loaded (async sessions forbid implicit lazy loads)."""
    # The ORM columns are Mapped[str], but the database pins every value to
    # the same vocabulary the Out Literals publish via CHECK constraints
    # (ck_breeding_records_method/ck_breeding_records_outcome over
    # models.enums.BreedingMethod/BreedingOutcome, and
    # ck_breeding_loss_cause over models.constants.PREGNANCY_LOSS_CAUSES,
    # which equals PregnancyLossCauseWithSystem's members including the
    # server-owned ANIMAL_STATUS_CHANGE). Verified against the model enums;
    # the cast narrows the proven-enum str to the wire Literal, it does not
    # loosen anything.
    return BreedingRecordOut(
        id=br.id,
        doe_id=br.doe_id,
        buck_id=br.buck_id,
        semen_sire_name=br.semen_sire_name,
        breeding_date=br.breeding_date,
        method=cast(BreedingMethodStr, br.method),
        heat_cycle_number=br.heat_cycle_number,
        ultrasound_date=br.ultrasound_date,
        ultrasound_result_date=br.ultrasound_result_date,
        ultrasound_done=br.ultrasound_done,
        pregnant=br.pregnant,
        kid_count_detected=br.kid_count_detected,
        expected_kidding_date=br.expected_kidding_date,
        outcome=cast(BreedingOutcomeStr, br.outcome),
        loss_date=br.loss_date,
        loss_cause=(
            cast(PregnancyLossCauseWithSystem, br.loss_cause) if br.loss_cause is not None else None
        ),
        loss_notes=br.loss_notes,
        loss_recorded_by_id=br.loss_recorded_by_id,
        loss_recorded_at=br.loss_recorded_at,
        created_at=br.created_at,
        has_kidding=br.kidding_record is not None,
        doe_tag=br.doe.tag_number,
        buck_tag=br.buck.tag_number if br.buck is not None else None,
        # CHECK-constrained to models.enums.ServiceOrigin (ck_breeding_records_service_origin).
        service_origin=cast(ServiceOriginStr, br.service_origin),
        service_date_estimated=br.service_date_estimated,
        # CHECK-constrained to models.enums.PregnancyConfirmedBy.
        confirmed_by=cast("PregnancyConfirmedByStr | None", br.confirmed_by),
        external_sire_note=br.external_sire_note,
        external_sire_breed=br.external_sire_breed,
        # CHECK-constrained to models.enums.Bucket (ck_animals_current_bucket).
        doe_current_bucket=cast(BucketStr, br.doe.current_bucket),
    )


async def visible_to(
    db: AsyncSession,
    task: Task,
    user: User,
    farm: Farm,
    membership: FarmMembership | None,
    *,
    perms: Set[str] | None = None,
    lock_assignee: bool = False,
) -> bool:
    """Return the object-level equivalent of ``services.tasks.task_scope``.

    TWIN IMPLEMENTATION — this row-at-a-time evaluator and the SQL predicate
    in ``app/services/tasks.py::task_scope`` encode ONE contract: role duties,
    personal duties, the fallback-visibility-while-assignee-unavailable
    window (including the nested assignee-availability EXISTS mirrored here
    as the assignee membership + user-tombstone lookups), and the
    supervisory team view. The engines cannot be merged without a behavioral
    rewrite (one builds sets in SQL, one evaluates a single row under
    optional FOR UPDATE pins), so ``tests/test_task_visibility_parity.py``
    enumerates every DB-reachable task/assignee/membership/permission
    combination and fails on any disagreement. Change the contract here →
    change the twin and the parity matrix too.

    ``perms`` is the caller's effective permission set: with
    ``tasks.view_all`` (duties-03) and an active membership, every duty
    assigned to a role or a worker is the caller's to see and, on the
    complete/skip/record routes, to close (recorded as completed_by, as the
    owner is). The owner's unassigned to-dos stay the owner's. Omitted (None)
    means the caller's own duties, as task_scope.

    A role stored beside a named worker is a continuity fallback, not a second
    live assignment. Same-role peers see it only after the assignee becomes
    inactive or their global account is tombstoned. ``lock_assignee`` pins the
    Membership then User rows for mutations, so reactivation/deactivation and
    account deletion serialize on one defensible authorization decision. This
    lock order matches worker lifecycle routes. The team view does not depend
    on the assignee's state, so it takes no assignee locks.
    """
    if farm.owner_id == user.id:
        return True
    if task.assigned_user_id == user.id:
        return True
    if membership is None:
        return False
    if perms is not None and TASKS_VIEW_ALL in perms:
        return task.assigned_role_id is not None or task.assigned_user_id is not None
    if membership.role_id is None:
        return False
    if task.assigned_user_id is None:
        return task.assigned_role_id == membership.role_id
    if task.status != TaskStatus.PENDING.value:
        return False

    assignee_membership_statement = select(FarmMembership).where(
        FarmMembership.farm_id == task.farm_id,
        FarmMembership.user_id == task.assigned_user_id,
    )
    if lock_assignee:
        assignee_membership_statement = assignee_membership_statement.with_for_update(read=True)
    assignee_membership = (await db.execute(assignee_membership_statement)).scalar_one_or_none()
    assignee_user_statement = select(User.deleted_at).where(User.id == task.assigned_user_id)
    if lock_assignee:
        assignee_user_statement = assignee_user_statement.with_for_update(read=True)
    assignee_deleted_at = (await db.execute(assignee_user_statement)).scalar_one_or_none()
    if (
        assignee_deleted_at is None
        and assignee_membership is not None
        and assignee_membership.is_active
    ):
        return False
    fallback_role_id = task.assigned_role_id or (
        assignee_membership.role_id if assignee_membership is not None else None
    )
    return fallback_role_id == membership.role_id


async def with_event_products(
    db: AsyncSession, farm_id: int, outs: list[HealthEventOut]
) -> list[HealthEventOut]:
    """medicine-register: each record's linked products (given, or left out
    for that goat), in one extra IN statement for the whole list."""
    links = await event_products(db, farm_id, [out.id for out in outs])
    for out in outs:
        out.products = [
            HealthEventProductOut(
                product_id=link.product_id,
                name=link.name,
                position=link.position,
                given=link.given,
                # medicine-fu-01: the dose basis stored when the record was saved.
                dose_weight_kg=float(link.dose.weight_kg) if link.dose else None,
                dose_weight_on=link.dose.weight_on if link.dose else None,
                dose_band_kg=(
                    float(link.dose.band_kg)
                    if link.dose is not None and link.dose.band_kg is not None
                    else None
                ),
                dose_mg_per_kg=float(link.dose.mg_per_kg) if link.dose else None,
                dose_mg=float(link.dose.mg) if link.dose else None,
                dose_ml=(
                    float(link.dose.ml)
                    if link.dose is not None and link.dose.ml is not None
                    else None
                ),
                dose_dilute=link.dose.dilute if link.dose else None,
            )
            for link in links.get(out.id, ())
        ]
    return outs
