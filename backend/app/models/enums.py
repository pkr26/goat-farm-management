"""String enums (values stored verbatim in PostgreSQL text columns)."""

# Kept from the v1 port on purpose: str/Enum mix-ins (not StrEnum) and the
# original punctuation in docstrings/comments/protocol strings.
# ruff: noqa: UP042

import enum


def sql_in_values(vocabulary: type[enum.Enum] | tuple[str, ...]) -> str:
    """Render the quoted IN-list of a vocabulary for a CHECK constraint.

    Single-sourcing: the same enum members back the Python enum classes, the
    model CHECK constraints and (historically) the migration DDL literals.
    Deriving the SQL text here means a vocabulary change surfaces as one
    reviewable enum edit instead of silently diverging between the ORM and
    the database. The rendered bytes are pinned by
    tests/test_domain_check_constraints.py, so a member added without its
    migration fails loudly rather than drifting.
    """
    values = (
        tuple(member.value for member in vocabulary) if isinstance(vocabulary, type) else vocabulary
    )
    return ", ".join(f"'{value}'" for value in values)


class Bucket(str, enum.Enum):
    QUARANTINE = "QUARANTINE"
    FOUNDATION = "FOUNDATION"
    BREEDING = "BREEDING"
    PREGNANCY_EARLY = "PREGNANCY_EARLY"
    PREGNANCY_LATE = "PREGNANCY_LATE"
    DELIVERY = "DELIVERY"
    RECOVERY = "RECOVERY"
    RESTING = "RESTING"
    MALE_KIDS = "MALE_KIDS"
    FEMALE_KIDS = "FEMALE_KIDS"


class BucketRationChange(str, enum.Enum):
    """Why a farm's bucket ration setting changed (bucket_feed_setting_history)."""

    SET = "SET"  # fixed (or re-fixed) through POST /api/feeding/settings
    RESET = "RESET"  # back to automatic through DELETE /api/feeding/settings/{bucket}
    # Archived by migration c5e7a9b1d3f4: saved under the old per-line Edit
    # meaning, cleared so it never reads as a fixed amount.
    LEGACY_RESET = "LEGACY_RESET"


class AnimalStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    SOLD = "SOLD"
    DEAD = "DEAD"
    CULLED = "CULLED"


class AnimalSource(str, enum.Enum):
    BORN = "BORN"
    PURCHASED = "PURCHASED"


class Sex(str, enum.Enum):
    M = "M"
    F = "F"


class PurchasePurpose(str, enum.Enum):
    """What a purchase batch was bought for (decision-7-extras). A batch of
    males bought as BREEDING_SIRE creates its animals kept for breeding
    (``Animal.retain_as_sire``), out of the sale suggestions."""

    FATTENING = "FATTENING"
    BREEDING_SIRE = "BREEDING_SIRE"


class BirthType(str, enum.Enum):
    SINGLE = "SINGLE"
    TWIN = "TWIN"
    TRIPLET = "TRIPLET"
    QUADRUPLET = "QUADRUPLET"
    # MULTIPLET (5+ kids) was never producible: the kidding service rejects litters above the
    # species maximum (4 for goats) with LitterSizeError. Removed from the vocabulary by
    # cad1e2f3a4b5.


class BreedingMethod(str, enum.Enum):
    NATURAL = "NATURAL"
    AI = "AI"  # artificial insemination, conventional semen
    AI_SEXED = "AI_SEXED"  # sexed semen (~90% female)


class PregnancyConfirmedBy(str, enum.Enum):
    """Whose word a pregnancy recorded from an estimated service date rests on
    (quarantine-v2 round B, repair 5): the seller's or a neighbour's word, the
    vet's own examination, or a scan. The seller's word never ends the vet's
    'visibly late in pregnancy' look (IR39)."""

    SELLER_WORD = "SELLER_WORD"
    VET = "VET"
    SCAN = "SCAN"


class ServiceOrigin(str, enum.Enum):
    """Who served the doe (breeding-01).

    HERD is one of the farm's own bucks (or, for a legacy AI record, a semen
    buck). EXTERNAL is the seller's or a neighbour's buck: a pregnancy the
    farm records from an estimated service date, never a herd animal.
    """

    HERD = "HERD"
    EXTERNAL = "EXTERNAL"


class BreedingOutcome(str, enum.Enum):
    PENDING = "PENDING"
    CONFIRMED_PREGNANT = "CONFIRMED_PREGNANT"
    FAILED = "FAILED"
    ABORTED = "ABORTED"
    # Terminal: the doe left the herd (sold/dead/culled) before her pregnancy
    # check, so this service can never be assessed. Distinct from FAILED — a
    # negative scan is a recorded fact, this is the permanent absence of one.
    UNASSESSED = "UNASSESSED"


class BreedingAuditAction(str, enum.Enum):
    """What a breeding_record_audit row records (breeding-04).

    RECHECK_SCHEDULED: a pregnancy check that could not tell (an inconclusive
    scan) moved the planned check to a later day; the record stays PENDING.
    RESULT_CORRECTED: the owner's audited correction of a recorded result
    (breeding-04 phase B); no code writes it yet.
    """

    RESULT_CORRECTED = "RESULT_CORRECTED"
    RECHECK_SCHEDULED = "RECHECK_SCHEDULED"


class KiddingEase(str, enum.Enum):
    NORMAL = "NORMAL"
    ASSISTED = "ASSISTED"
    DIFFICULT = "DIFFICULT"
    CAESAREAN = "CAESAREAN"


class KidStatus(str, enum.Enum):
    ALIVE = "ALIVE"
    STILLBORN = "STILLBORN"
    DIED = "DIED"


class DamVaccineStatus(str, enum.Enum):
    """A dam's ET or tetanus status at her kidding (kidding-litter-and-colostrum,
    register Q4 and H06-PARTIAL): BOOSTED when a dose that boosted or completed
    her course fell in her pre-kidding window (services/vaccine_course
    dam_boosted), NOT_BOOSTED otherwise."""

    BOOSTED = "BOOSTED"
    NOT_BOOSTED = "NOT_BOOSTED"


class HealthEventType(str, enum.Enum):
    VACCINE = "VACCINE"
    DEWORMING = "DEWORMING"
    TREATMENT = "TREATMENT"
    FOOTBATH = "FOOTBATH"
    VITAMIN = "VITAMIN"
    EXAM = "EXAM"
    FECAL_EXAM = "FECAL_EXAM"


# health-07 (register H07-TIERS): how a seeded programme is run on this farm.
# CORE programmes are due by age and interval and show OVERDUE; the cadence
# runs them. CONDITIONAL ones (HS, CCPP, Anthrax) are off until the farm's
# own conditions turn them on (herd-vaccines-02 adds the switch). TRIGGERED
# ones (Tetanus, deworming, the coccidiostat) follow an event or a check,
# never elapsed time. ADVISORY ones (Black Quarter, Johne's) are information
# only. Only a CORE row is ever OVERDUE on the schedule page.
class ProgrammeTier(str, enum.Enum):
    CORE = "CORE"
    CONDITIONAL = "CONDITIONAL"
    TRIGGERED = "TRIGGERED"
    ADVISORY = "ADVISORY"


# health-07 (register Q1): how a whole-herd round credits a programme's
# earlier dose. 'reach' (built by hfu-08, services/health_rounds): a dose
# whose repeat date reaches the next whole-herd round less 28 days. 'none': no
# earlier dose is credited, only the round's own (deworming: every worm check
# lists its goats to be scored). NULL: a programme no herd round asks for.
# health-08-worm-checks deleted 'fraction' (a dose within half the repeat
# interval, every programme's rule before hfu-08; no seeded programme had it)
# with PRECREDIT_REPEAT_FRACTION, as register Q1 decided: migration
# c8e0a2b4d6f9 maps any such row to 'none'.
class PrecreditRule(str, enum.Enum):
    REACH = "reach"
    NONE = "none"


# medicine-register: what a farm-registered product is (medicine_products.kind).
# A MEDICINE carries ticked active ingredients and holds by the goat table; a
# VACCINE names the programmes it protects against and holds only by its
# label (register CAL-BAKRID D: vaccines zero unless labelled).
class MedicineKind(str, enum.Enum):
    MEDICINE = "MEDICINE"
    VACCINE = "VACCINE"


# The event types a seeded programme is recorded as (vaccine_templates.event_type).
SCHEDULE_EVENT_TYPES: tuple[str, ...] = (
    HealthEventType.VACCINE.value,
    HealthEventType.DEWORMING.value,
    HealthEventType.TREATMENT.value,
)


# Bounded mortality vocabulary for death recording and reporting. Bound to
# animals.mortality_cause_code since c9d0e1f2a3b4 (ck_animals_mortality_cause_code),
# beside the legacy free-text mortality_cause: the coded column keeps
# mortality reports comparable across farms and clients.
class MortalityCause(str, enum.Enum):
    PNEUMONIA = "PNEUMONIA"
    DIARRHOEA = "DIARRHOEA"
    COLIBACILLOSIS = "COLIBACILLOSIS"
    ENTEROTOXAEMIA = "ENTEROTOXAEMIA"
    PPR_SUSPECTED = "PPR_SUSPECTED"
    FMD_SUSPECTED = "FMD_SUSPECTED"
    GOAT_POX_SUSPECTED = "GOAT_POX_SUSPECTED"
    PARASITISM = "PARASITISM"
    COCCIDIOSIS = "COCCIDIOSIS"
    NUTRITIONAL = "NUTRITIONAL"
    HEAT_STRESS = "HEAT_STRESS"
    PREDATION = "PREDATION"
    ACCIDENT = "ACCIDENT"
    DYSTOCIA = "DYSTOCIA"
    OLD_AGE = "OLD_AGE"
    OTHER = "OTHER"
    UNKNOWN = "UNKNOWN"
    # quarantine-v2 round B (R40 (3), R45 (1), R47): a slaughter-only goat
    # put down by a vet (an explained death), and a death the vet suspects of
    # CCPP (a scheduled disease).
    PUT_DOWN = "PUT_DOWN"
    CCPP_SUSPECTED = "CCPP_SUSPECTED"


# Bounded carcass-disposal vocabulary (husbandry-standards death audit). The
# column predates the enum as free text; the CHECK now pins it so mortality
# reports stay comparable across farms.
class DisposalMethod(str, enum.Enum):
    DEEP_BURIAL = "DEEP_BURIAL"  # deep pit with lime, away from water sources
    BURNING = "BURNING"  # incineration
    RENDERING = "RENDERING"  # licensed rendering plant
    COMPOSTING = "COMPOSTING"
    OTHER = "OTHER"


# Bounded administration-route vocabulary for health events (was free text
# like "SC"/"Oral"; canonical upper-case codes now).
class AdministrationRoute(str, enum.Enum):
    SC = "SC"  # subcutaneous
    IM = "IM"  # intramuscular
    IV = "IV"  # intravenous
    ORAL = "ORAL"  # drench/bolus
    TOPICAL = "TOPICAL"  # pour-on, spray, dip
    INTRANASAL = "INTRANASAL"


# Osmanabadi phenotype vocabulary (~73% of the breed is black; the rest are
# black-patched/brown/white/spotted). Stored lowercase: it is a physical
# description, not a status code.
class CoatColor(str, enum.Enum):
    BLACK = "black"
    BLACK_PATCHED = "black_patched"
    BROWN = "brown"
    WHITE = "white"
    SPOTTED = "spotted"


class IngredientCategory(str, enum.Enum):
    ROUGHAGE_WET = "ROUGHAGE_WET"
    ROUGHAGE_DRY = "ROUGHAGE_DRY"
    CONCENTRATE = "CONCENTRATE"


class FeedingShift(str, enum.Enum):
    MORNING = "MORNING"
    AFTERNOON = "AFTERNOON"
    NIGHT = "NIGHT"


class TransactionType(str, enum.Enum):
    INCOME = "INCOME"
    EXPENSE = "EXPENSE"


class TransactionCategory(str, enum.Enum):
    ANIMAL_SALE = "ANIMAL_SALE"
    ANIMAL_PURCHASE = "ANIMAL_PURCHASE"
    FEED = "FEED"
    MEDICINE = "MEDICINE"
    VET = "VET"
    LABOUR = "LABOUR"
    EQUIPMENT = "EQUIPMENT"
    MANURE = "MANURE"
    OTHER = "OTHER"


class TaskStatus(str, enum.Enum):
    PENDING = "PENDING"
    DONE = "DONE"
    SKIPPED = "SKIPPED"
    VERIFIED = "VERIFIED"  # DONE + confirmed by a verifying role (e.g. Cleaner Manager)


class TaskCategory(str, enum.Enum):
    VACCINE = "VACCINE"
    DEWORMING = "DEWORMING"
    ULTRASOUND = "ULTRASOUND"
    KIDDING_DUE = "KIDDING_DUE"
    WEANING = "WEANING"
    BUCKET_MOVE = "BUCKET_MOVE"
    QUARANTINE = "QUARANTINE"
    FEED = "FEED"
    CLEANING = "CLEANING"
    OTHER = "OTHER"
    # Husbandry-standards categories: workflow duties generated by their
    # domain services, not creatable through the manual-duty endpoint.
    KIDDING_WATCH = "KIDDING_WATCH"
    BIRTHING_KIT = "BIRTHING_KIT"
    HEALTH_CHECK = "HEALTH_CHECK"
    HEAT_WATCH = "HEAT_WATCH"
    HOOF_TRIMMING = "HOOF_TRIMMING"
    SPRAYING = "SPRAYING"
    DISINFECTION = "DISINFECTION"
    WEIGHING = "WEIGHING"
    REBREED = "REBREED"
    BUCK_ROTATION = "BUCK_ROTATION"
    INSURANCE = "INSURANCE"
    # Daily trough round (Deccan summer: lactating does need 10-15 L/day);
    # generated by the cadence sweep, never creatable manually.
    WATER = "WATER"
    # Monthly FAMACHA anemia check, generated by cadence rather than manually.
    FAMACHA = "FAMACHA"
    # feeding-05: the one grouped "buy feed" reminder per farm, kept in step
    # with the stock (services/feed_reorder.sync_feed_reorder_duty). A
    # purchasing decision, so it routes to the Farm Manager, never the Feeder.
    FEED_REORDER = "FEED_REORDER"


class ScreeningImageStatus(str, enum.Enum):
    """Lifecycle of one uploaded photo.

    PENDING waits for the worker: a direct upload until its bytes land
    (re-probed every five minutes while its form is live), or a photo already
    stored and sanitised while its farm's daily call budget is spent, until
    the farm's next local midnight. PROCESSING: a worker has claimed it.

    The results are HEALTHY (the gate found nothing; the cascade stops
    there), UNASSESSABLE (the photo cannot be assessed) and FLAGGED (something
    worth a human look). SKIPPED is never a result: the photo was not
    screened. It is a duplicate of a copy that was, is being or will be
    screened, a superseded copy, an upload that never arrived or was removed,
    or rejected bytes. ERROR is retried hourly while attempts remain; a budget
    stop part-way keeps its evidence. See the screening pipeline.
    """

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    HEALTHY = "HEALTHY"
    UNASSESSABLE = "UNASSESSABLE"
    FLAGGED = "FLAGGED"
    SKIPPED = "SKIPPED"
    ERROR = "ERROR"


class ScreeningStage(str, enum.Enum):
    """Which cascade step produced a run.

    DETECT splits a multi-goat photo into per-goat crops (Phase 3). GATE is
    the cheap first look every photo/crop gets. CROSS_CHECK is the
    second-provider opinion that runs only on flagged photos (rotation
    Phase 2). SPECIALIST_* runs refine gate observations per body region
    into disease-specific findings.
    """

    DETECT = "DETECT"
    GATE = "GATE"
    CROSS_CHECK = "CROSS_CHECK"
    SPECIALIST_SKIN = "SPECIALIST_SKIN"
    SPECIALIST_EYE = "SPECIALIST_EYE"
    SPECIALIST_HOOF = "SPECIALIST_HOOF"
    SPECIALIST_UDDER = "SPECIALIST_UDDER"
    SPECIALIST_GENERAL = "SPECIALIST_GENERAL"


class ScreeningSeverity(str, enum.Enum):
    """Specialist-assessed severity of a finding (reported, not clinical)."""

    MILD = "mild"
    MODERATE = "moderate"
    SEVERE = "severe"


class ScreeningRunStatus(str, enum.Enum):
    OK = "OK"
    ERROR = "ERROR"


class ScreeningFindingStatus(str, enum.Enum):
    """Vet review verdict on a model finding. pending_review rows are the
    review queue; confirmed/rejected rows accumulate as training labels."""

    PENDING_REVIEW = "PENDING_REVIEW"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"


# herd-round-deferrals-and-spacing (register Q17, CAL-GOAT-POX, CAL-FMD,
# CAL-BAKRID, Q2, Q14, H06-PARTIAL; principles audit pa-01): why the one
# deferral rule (services/vaccine_deferrals.deferral_for) leaves a goat off a
# vaccine list on a day, in precedence order. Stored on a deferral row
# (vaccine_deferrals.reason) and on a dose given anyway
# (health_events.deferral_reasons).
class DeferralReason(str, enum.Enum):
    DISEASE_HOLD = "DISEASE_HOLD"
    QUIET_PERIOD = "QUIET_PERIOD"
    BAKRID_FMD = "BAKRID_FMD"
    BAKRID_VACCINE = "BAKRID_VACCINE"
    MARKET_READY_FMD = "MARKET_READY_FMD"
    PPR_LATE_PREGNANCY = "PPR_LATE_PREGNANCY"
    PPR_POSSIBLE_PREGNANCY = "PPR_POSSIBLE_PREGNANCY"
    LIVE_VACCINE_POSSIBLE_PREGNANCY = "LIVE_VACCINE_POSSIBLE_PREGNANCY"
    PPR_PREGNANCY_DAY_UNKNOWN = "PPR_PREGNANCY_DAY_UNKNOWN"
    EARLY_PREGNANCY = "EARLY_PREGNANCY"
    FMD_CLOSTRIDIAL_SPACING = "FMD_CLOSTRIDIAL_SPACING"
    FITNESS = "FITNESS"
    # dated-repeats-and-young-stock-guards (register Q6, Q17): a kid's owed
    # second PPR or Goat Pox dose waits out June to September.
    JUVENILE_SECOND_DOSE_SEASON = "JUVENILE_SECOND_DOSE_SEASON"
    # quarantine-v2 (register H08-GAP 'quarantine keeps 7 days'; R11): a goat
    # in batch quarantine gets no PPR, goat pox, FMD, HS or CCPP within 7 days
    # after a drench, while her quarantine drench is owed, or in the 7 days
    # before a drench step listing her.
    QUARANTINE_DRENCH_SPACING = "QUARANTINE_DRENCH_SPACING"
    # quarantine-v2 (OD-18 3.3; R32): no vaccine on the day a goat leaves
    # quarantine.
    RELEASED_TODAY = "RELEASED_TODAY"


# The signs a crew's 'Not fit today' mark records (register Q17 decision 6:
# FAMACHA 4-5, bottle jaw, body condition under 2, a rectal temperature of
# 40.0 °C or more, visibly ill); vaccine_fitness_marks.signs.
class FitnessSign(str, enum.Enum):
    FAMACHA_4_5 = "FAMACHA_4_5"
    BOTTLE_JAW = "BOTTLE_JAW"
    BCS_UNDER_2 = "BCS_UNDER_2"
    FEVER = "FEVER"
    ILL = "ILL"


# Why a goat was left out of a herd round by hand (principles audit pa-23
# part 4; health_round_exclusions.exclusion_kind). OTHER (the default: not
# found, tag unreadable, any reason-only exclusion) on a vaccine round is
# owed at the next 1st or 15th session; NOT_ELIGIBLE (the vet's decision, or
# too young) and NO_DOSE_OWED (the farm owner only) end the dose;
# LEFT_THE_HERD is written only by the departure writers.
class ExclusionKind(str, enum.Enum):
    OTHER = "OTHER"
    NOT_ELIGIBLE = "NOT_ELIGIBLE"
    NO_DOSE_OWED = "NO_DOSE_OWED"
    LEFT_THE_HERD = "LEFT_THE_HERD"
