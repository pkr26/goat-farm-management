"""Pydantic schemas for the health module."""

import datetime as dt
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel, model_validator

from ..models import MAX_BATCH_COUNT, MAX_WITHDRAWAL_DAYS
from ..models.medicine_reference import (
    DOSED_ON_MAX_LAG_DAYS,
    MAX_COURSE_DAYS,
    MAX_PRODUCTS_PER_RECORD,
)
from .animals import BucketStr
from .common import (
    MAX_FREE_TEXT_LENGTH,
    MAX_INT32_ID,
    BoundedId,
    NonNegativeMoneyFloat,
    PastOrTodayDate,
    PostgresText,
    StrictBool,
    StrictInputModel,
    StrictInt,
)
from .summaries import AnimalIdentityOut
from .tick_checks import TickCheckIn, TickDrugStr

# Mirrors models.HealthEventType (v1 coerced anything else to TREATMENT;
# the JSON API rejects unknown types with 422 instead).
# EXAM (arrival/clinical inspection) and FECAL_EXAM (dung exam result) share
# TREATMENT's rules: no schedule-template linkage, spend booked as VET.
HealthEventTypeStr = Literal[
    "VACCINE", "DEWORMING", "TREATMENT", "FOOTBATH", "VITAMIN", "EXAM", "FECAL_EXAM"
]
# Bounded administration-route vocabulary (models.enums.AdministrationRoute;
# ck_health_events_route). Was free text ("SC", "Oral", ...); the canonical
# codes are upper-case.
AdministrationRouteStr = Literal["SC", "IM", "IV", "ORAL", "TOPICAL", "INTRANASAL"]
# Ad-hoc bucket treatments stay at 250 in the API. Batch-linked quarantine
# protocols must cover every schema-valid purchase batch; otherwise counts
# 251..MAX_BATCH_COUNT create duties that can never be completed.
MAX_BULK_BUCKET_TARGETS = 250
MAX_BULK_HEALTH_TARGETS = MAX_BATCH_COUNT
# Ceiling for a manually supplied next_due_date, anchored to the event date
# exactly like MAX_WITHDRAWAL_DAYS. Ten years is far beyond any vaccination or
# deworming cadence (the longest seeded repeat cycle is annual), yet close
# enough to catch the mistyped year that would otherwise pin an immutable
# schedule — and its generated duties — decades into the future. DB twin:
# ck_health_events_next_due_bounded.
MAX_NEXT_DUE_DAYS = 3650
# hfu-16: given_before_purchase records the seller's dose of one animal, dated
# before its purchase date. The rest of the record is the seller's business:
# it books no farm expense (a cost would land in the ledger before the farm
# owned the animal), completes no duty and reports no scheduled disease, and a
# pen or batch has no shared seller's card. health-fu-04: it does carry the
# withdrawal date on the seller's card. One that runs past the purchase holds
# the sale and cull through the existing guards (api/animals.py,
# api/finance.py read max(withdrawal_until)); an earlier one never matches a
# sale date, which cannot predate the purchase.
GIVEN_BEFORE_PURCHASE_SCOPE_DETAIL = (
    "given_before_purchase applies only to an unlinked vaccine or deworming record for "
    "one animal, with no cost or suspected scheduled disease"
)
# health-fu-04, quarantine-v2 (R9 (1), Q18 (2)): the record route
# (api/health.py _record_event_mutation) refuses the flag unless the animal
# has a purchase date and the dose is dated on or before it. A farm-born
# animal has no seller, and a dose dated after the purchase is the farm's
# own. A seller's dose on the purchase day takes the flag (a purchase-day dose
# never exempts a goat from her quarantine doses) and still gets the server's
# withdrawal date. Byte-pinned for the frontend (server-error-phrases.ts).
GIVEN_BEFORE_PURCHASE_DATE_DETAIL = (
    "given_before_purchase applies only to a bought animal's dose dated on or before its "
    "purchase date"
)
# quarantine-v2 (R9 (3), pa-41 (6)): 'card seen' is a seller's dose's own fact.
SELLER_CARD_SEEN_SCOPE_DETAIL = "seller_card_seen applies only to a dose given before purchase"
# quarantine-v2 (R10): the goats of a quarantine drench that are not drinking
# today are left out of it and drenched tomorrow. Only on a linked quarantine
# drench step.
DRENCH_LATER_SCOPE_DETAIL = (
    "drench_later_ids applies only to a deworming record linked to a quarantine drench step"
)
# health-06: HealthEventIn.schedule_components confirms which of a linked
# duty's vaccines the dose administered (the health form's ticks on a combined
# ET + Tetanus duty), so a disease target in Telugu still records exactly what
# was given. What the record then counts for is the evidence rule's
# (services/health.record_programme_names): a pre-kidding ET + TT dose counts
# for its course, ET and Tetanus (hfu-08). The route checks the names against the duty
# (services/health.confirmed_schedule_components); the schema checks the shape.
SCHEDULE_COMPONENTS_NEED_DUTY_DETAIL = (
    "schedule_components applies only to a vaccine or deworming record linked to a duty"
)
SCHEDULE_COMPONENTS_TWICE_DETAIL = "schedule_components names a vaccine twice"
# A record confirms one vaccine, or the two of a combined ET + Tetanus
# product; the bound only keeps a malformed list short.
MAX_SCHEDULE_COMPONENTS = 4
ScheduleComponentName = Annotated[PostgresText, Field(min_length=1, max_length=120)]


# herd-round-deferrals-and-spacing: the byte-pinned refusals of the one
# deferral rule's routes (lib/server-error-phrases.ts maps them).
VACCINE_DEFERRED_DETAIL = (
    "Some of these goats are left out of this vaccine today ({animals}); leave them out, or "
    "name each one already vaccinated in vaccine_deferral_given_ids"
)
VACCINE_DEFERRAL_GIVEN_NOT_TARGET_DETAIL = (
    "vaccine_deferral_given_ids names a goat this record does not dose"
)
VACCINE_DEFERRAL_GIVEN_SCOPE_DETAIL = (
    "vaccine_deferral_given_ids applies only to a vaccine record that is not a seller's dose"
)
FITNESS_FEVER_TEMPERATURE_DETAIL = (
    "A fever is a rectal temperature of 40.0 °C or more: record the temperature you took, "
    "or leave the fever sign off"
)
FITNESS_TEMPERATURE_IS_FEVER_DETAIL = (
    "A temperature of 40.0 °C or more is a fever: tick the fever sign"
)
EXCLUSION_NO_DOSE_OWED_OWNER_DETAIL = "Only the farm owner can leave a goat out as 'No dose owed'"
EXCLUSION_KIND_VACCINE_ONLY_DETAIL = (
    "Only a vaccination round takes 'Not eligible' or 'No dose owed'; leave a goat out of a "
    "worm check with a reason"
)
EXCLUSION_KIND_ADDITION_DETAIL = "A goat added to a round takes no exclusion kind"
OWED_ROUND_ADDITION_DETAIL = (
    "An owed-doses round lists only the goats it was issued for; add nobody to it"
)
FITNESS_MARK_VOID_FORBIDDEN_DETAIL = (
    "Only the farm owner, or whoever recorded this mark on the same farm day, can void it"
)
FITNESS_MARK_ALREADY_VOIDED_DETAIL = "This fitness mark is already voided"
FitnessSignStr = Literal["FAMACHA_4_5", "BOTTLE_JAW", "BCS_UNDER_2", "FEVER", "ILL"]
ExclusionKindInStr = Literal["OTHER", "NOT_ELIGIBLE", "NO_DOSE_OWED"]


class MovementRestrictionClearIn(StrictInputModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    clearance_reference: PostgresText = Field(min_length=1, max_length=255)
    # int4 column ceiling via the shared bound, not a restated literal.
    expected_restriction_version: Annotated[StrictInt, Field(ge=1, le=MAX_INT32_ID)]


class HealthEventProductOut(BaseModel):
    """A registered product linked to a record (medicine-register), and
    (medicine-fu-01) the dose the medicine check showed for it when the
    record was saved: the weight it was measured to and its date, the band's
    top weight (by band), the dose in mg per kg and in mg, the ml (none
    without a usable strength) and whether it is diluted for a kid. All null
    when no dose line applied."""

    product_id: int
    name: str
    position: int
    given: bool
    dose_weight_kg: float | None = None
    dose_weight_on: dt.date | None = None
    dose_band_kg: float | None = None
    dose_mg_per_kg: float | None = None
    dose_mg: float | None = None
    dose_ml: float | None = None
    dose_dilute: bool | None = None


class HealthEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    # Batch-level legacy/import rows may target a purchase batch without an
    # individual animal; the database explicitly permits that shape.
    animal_id: int | None
    purchase_batch_id: int | None
    date: dt.date
    type: HealthEventTypeStr
    product_name: str | None
    disease_target: str | None
    dose: str | None
    route: AdministrationRouteStr | None
    vet_name: str | None
    cost: float | None
    next_due_date: dt.date | None
    schedule_template_name: str | None
    next_due_authority: str | None
    product_lot: str | None
    product_manufactured_on: dt.date | None
    product_expires_on: dt.date | None
    vaccine_valid_until: dt.date | None
    certificate_number: str | None
    official_tag_number: str | None
    administered_by: str | None
    withdrawal_until: dt.date | None
    suspected_scheduled_disease: bool
    authority_notified_at: dt.date | None
    isolation_started_at: dt.date | None
    notes: str | None
    # Row-insertion timestamp: distinguishes a same-day entry from a backdated record, which is the
    # insurance/withdrawal evidence the model carries the column for.
    created_at: dt.datetime
    animal_tag: str | None = None
    # hfu-09. Who entered the record (the creator may void it the same farm
    # day). A voided record stays in every list, struck through: voided_at,
    # voided_by_id and void_reason say when, by whom and why. entry_id is the
    # first record of the submission it was entered with (None for a legacy
    # record the upgrade could not group): the whole entry can be voided.
    created_by_id: int | None = None
    voided_at: dt.datetime | None = None
    voided_by_id: int | None = None
    void_reason: str | None = None
    entry_id: int | None = None
    # medicine-register. The substances given (reference codes), the hold the
    # register's rule gave (withdrawal_rule_until, on withdrawal_rule's basis:
    # LABEL, TABLE, OFF_LABEL, DEFAULT, UNREGISTERED, UNNAMED or
    # PROHIBITED_GIVEN), the vet's authority for a shorter one, a course's
    # days, the toltrazuril manure heap's date, the cautions acknowledged
    # ('Given anyway'), the day the doses were given when later than the
    # record's date, whether a treatment gave no medicine, and the registered
    # products of the handling (given false for one this goat was left out
    # of). Older records carry the defaults.
    substances: list[str] = []
    withdrawal_rule_until: dt.date | None = None
    withdrawal_rule: str | None = None
    withdrawal_authority: str | None = None
    course_days: int | None = None
    manure_heap_until: dt.date | None = None
    medicine_cautions: list[str] = []
    # quarantine-v2 (R9): the seller gave this dose before the purchase, and
    # whether the card was seen (a seller's vaccine with neither the card nor
    # a certificate number is history only).
    given_before_purchase: bool = False
    seller_card_seen: bool = False
    dosed_on: dt.date | None = None
    no_medicine_given: bool = False
    products: list[HealthEventProductOut] = []
    # medicine-fu-01: how the prescription of a row giving an antibiotic,
    # NSAID, tick fever medicine or refused drug stands (PRESCRIBED, MISSING:
    # already given without it, the vet reviews it, SELLER: a seller's dose),
    # its number or date, and a reserve antibiotic's justification.
    prescription_ref: str | None = None
    reserve_justification_kind: str | None = None
    reserve_justification: str | None = None
    prescription_state: str | None = None
    # herd-round-deferrals-and-spacing: the deferral reasons a dose given
    # anyway ('Vaccinated anyway': a camp team's, the vet's order) overrode,
    # in the rule's order (DeferralReason values). Empty otherwise.
    deferral_reasons: list[str] = []


class HealthEventMutationOut(RootModel[list[HealthEventOut]]):
    """Root-list wrapper keeps the established JSON-array response shape."""


class HealthEventListOut(BaseModel):
    """A visible page of the farm health ledger.

    `total` is deliberately returned with every page so the UI does not imply
    that the requested page is the complete statutory/audit history.
    """

    events: list[HealthEventOut]
    total: int
    limit: int
    offset: int


class RoundAskOut(BaseModel):
    """Another open duty that still asks an animal for one component (hfu-04).

    The duty is identified like a duty on the board (title_key and
    title_args render its localized title; title is the English fallback),
    so the crew can find it and give the dose once.

    kind "round" (the default) is another open herd round: record the dose
    in either round. kind "batch" (hfu-17) is the animal's own purchase-batch
    protocol duty, due on due_date: a dose recorded through this round
    leaves the animal out of that duty's review, unless combined, an
    ET + Tetanus duty, which still lists it for its tetanus (ask the vet).
    """

    task_id: int
    title_key: str | None
    title_args: dict[str, Any]
    title: str
    component: str
    kind: Literal["round", "batch"] = "round"
    due_date: dt.date | None = None
    combined: bool = False


class PregnancyNoteOut(BaseModel):
    """health-fu-03: a pregnant doe on a dosing list, and what to watch.

    kind NO_BENZIMIDAZOLE: a deworming list (the quarantine's day-4 duty, a
    herd deworming round) and the doe is below gestation day 45 on the dose
    day, or (health-07) a female 6 months or older in BREEDING, who runs with
    the bucks: no albendazole; fenbendazole with the farm's second drench drug
    in its place. LIVE_VACCINE: the quarantine's day-11 PPR or Goat Pox, at
    any gestation day: ask the vet first. PRE_KIDDING_ET: a list giving ET
    (the quarantine's ET + TT steps, a herd round's ET), and
    her pre-kidding ET + TT duty is PENDING and due on due_date, within 14
    days of the dose day (or overdue): one ET dose, recorded once. Nobody is
    left off the list.
    """

    animal_id: int
    animal_tag: str
    # On the dose day (the review's event date, or the farm's today). None
    # (health-07) on a NO_BENZIMIDAZOLE mark for a female in BREEDING with no
    # pregnancy recorded: she may be in kid.
    gestation_day: int | None
    kind: Literal["NO_BENZIMIDAZOLE", "LIVE_VACCINE", "PRE_KIDDING_ET"]
    due_date: dt.date | None = None


class VaccineDeferralOut(BaseModel):
    """herd-round-deferrals-and-spacing: a goat the one deferral rule leaves
    out of a vaccine today (services/vaccine_deferrals.deferral_for).

    ``reason`` is a DeferralReason value (a plain string: a newer server may
    send one an older client does not know); ``programme`` the vaccine
    (None: an unnamed one); ``give_from`` the day her dose is owed from
    (None: when the reason ends), ``give_from_estimated`` when it is a
    projection (an expected kidding date, a duty's due date). ``stored``:
    a row of this list written by the rule (``deferred_on`` its day), else
    judged live today. ``detail``: the reason's facts (variant, since,
    disease, task_id, title_key, due, signs, festival, gestation_day,
    marked_on, mark_id, clause, on, ekd)."""

    animal_id: int
    animal_tag: str = ""
    programme: str | None = None
    reason: str
    give_from: dt.date | None = None
    give_from_estimated: bool = False
    stored: bool = False
    deferred_on: dt.date | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class DiseaseHoldOut(BaseModel):
    """herd-round-deferrals-and-spacing (pa-01 (5)): an animal of the farm
    with an open disease hold, shown on every vaccine review: no vaccine for
    her, and none for her pen unless the AHD vet agrees."""

    animal_id: int
    animal_tag: str
    current_bucket: str
    status: str
    disease: str | None = None
    since: dt.date | None = None


class OwedSessionOut(BaseModel):
    """An owed-dose round's session (herd-round-deferrals-and-spacing): the
    1st or 15th (or the Bakrid catch-up day) it was issued for, its part and
    the festival whose catch-up it is."""

    session: dt.date
    part: int = 1
    festival: dt.date | None = None


class EndedElsewhereOut(BaseModel):
    """herd-round-deferrals-and-spacing (RI12, verification round 3): this
    round no longer asks the target for ``component`` because a person's
    'Not eligible' or 'No dose owed' (``exclusion_kind``, with its
    ``reason``) was recorded for her on another vaccine list after this one
    took her in. That list is identified like a duty on the board (title_key
    and title_args render its localized title; title is the English
    fallback). The round's other vaccines are still asked."""

    component: str
    task_id: int
    title_key: str | None
    title_args: dict[str, Any]
    title: str
    exclusion_kind: str
    reason: str
    recorded_at: dt.datetime


class HealthRoundTargetOut(BaseModel):
    animal_id: int
    animal_tag: str
    animal_status: str
    current_bucket: str
    covered_components: list[str]
    # Components covered by a dose recorded before this animal joined the
    # round (pre-credited at the snapshot: a quarantine protocol, camp or
    # earlier off-round dose), as opposed to a dose recorded against it.
    earlier_dose_components: list[str] = Field(default_factory=list)
    exclusion_reason: str | None
    excluded_by_id: int | None
    excluded_at: dt.datetime | None
    inclusion_reason: str | None
    added_at: dt.datetime
    # hfu-04: other PENDING herd rounds that list this animal (not excluded
    # there), declare a component this round still asks it for, and hold no
    # coverage of it yet. The same vaccine is asked twice until one of them
    # records it (credit_open_rounds then covers the other): give it once.
    # Empty for an excluded target and on a closed (DONE/SKIPPED) round.
    also_asked_by: list[RoundAskOut] = Field(default_factory=list)
    # health-fu-03: on an open herd round, a target doe that still needs a
    # dose here (not excluded, not covered): below gestation day 45 today on
    # a deworming round (NO_BENZIMIDAZOLE), or with her pre-kidding ET + TT
    # pending within 14 days on a round giving ET (PRE_KIDDING_ET). Empty
    # otherwise.
    pregnancy_notes: list[PregnancyNoteOut] = Field(default_factory=list)
    # herd-round-deferrals-and-spacing: the deferrals of this target's
    # components on this round: its stored rows, and on an open round today's
    # live reasons for its units still asked. exclusion_kind: OTHER,
    # NOT_ELIGIBLE, NO_DOSE_OWED or LEFT_THE_HERD for an excluded target.
    deferrals: list[VaccineDeferralOut] = Field(default_factory=list)
    exclusion_kind: str | None = None
    # RI12 (verification round 3): the units of a non-excluded target that a
    # decision on another list ended, one per component (the latest); empty
    # for a covered unit and for an excluded target.
    ended_elsewhere: list[EndedElsewhereOut] = Field(default_factory=list)


class HealthRoundCombinedTargetOut(BaseModel):
    """One combined vial a round accepts as a single review and record (hfu-09).

    ``target`` is the disease target to record (and the pen review's
    round_component), ``components`` the round components it covers, and
    ``template`` the programme the record is linked to.
    """

    target: str
    components: list[str]
    template: str


class HealthRoundOut(BaseModel):
    task_id: int
    task_status: str
    initialized: bool
    snapshot_at: dt.datetime | None
    required_components: list[str]
    total_targets: int
    excluded_targets: int
    covered_targets: int
    remaining_units: int
    # Active non-members a snapshot would declare today (the round's own
    # cohort rule).
    available_additions: int
    # Active non-members still in a purchase batch's quarantine: their batch
    # protocol schedules their doses, so the round leaves them out (health-02).
    # On a closed round, only those whose batch was on the farm while it ran
    # (hfu-13): bought by the day a DONE or VERIFIED round closed, or by the
    # snapshot day of a SKIPPED one (a batch bought later was never left off
    # it).
    quarantine_animals: int = 0
    # Whether their batch's release puts them on this round (hfu-02): it
    # lists them while the round is open, and catches up a CCPP/HS dose this
    # round gave once it is DONE or VERIFIED. True for a whole-herd round
    # that is open or ran; false for a SKIPPED round (hfu-13: the herd sat it
    # out too), a young-stock course round or a quarantine catch-up round,
    # which leave them to a later round.
    quarantine_joins_on_release: bool = False
    # Active, eligible non-members a whole-herd round leaves to the
    # young-stock course today: kids below its first-dose age, and animals
    # due that first dose or booster in a kids' or booster round this month
    # or next (health-03). Always 0 for a young-stock or CCPP round; a worm
    # check counts the kids under its 2-month gate (health-07).
    young_stock_animals: int = 0
    # hfu-04: what the kids' rounds do NOT give the kids counted above. A
    # whole-herd round gated by a course programme's first-dose age leaves
    # out the kids below it; the young-stock course doses them for its own
    # programmes only. The round's other components (HS in an HS round the
    # farm declares) wait for next year's round unless the vet adds the kid. Empty
    # when the round has no age gate, every component is a course programme
    # (FMD, PPR, Goat Pox), or the round is a young-stock or catch-up round.
    young_stock_gap_components: list[str] = Field(default_factory=list)
    # The age gate behind young_stock_animals (months), or None when the
    # round leaves nobody to the course for their age.
    young_stock_min_age_months: int | None = None
    # hfu-09: the combined vials this round accepts as one record (today only
    # "Enterotoxaemia (ET) + Tetanus (TT)" on a round asking both, in
    # practice a void catch-up). Empty otherwise.
    combined_targets: list[HealthRoundCombinedTargetOut] = Field(default_factory=list)
    targets: list[HealthRoundTargetOut]
    limit: int
    offset: int
    # herd-round-deferrals-and-spacing: the non-excluded targets with a unit
    # the one deferral rule deferred (and how many units), not yet covered;
    # an owed-dose round's session; the farm's open disease holds (up to 10)
    # and how many there are.
    deferred_targets: int = 0
    deferred_units: int = 0
    owed_session: OwedSessionOut | None = None
    open_disease_holds: list[DiseaseHoldOut] = Field(default_factory=list)
    open_disease_hold_count: int = 0


class HealthRoundTargetChangeIn(StrictInputModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    animal_ids: list[Annotated[StrictInt, Field(ge=1, le=MAX_INT32_ID)]] = Field(
        min_length=1, max_length=MAX_BULK_BUCKET_TARGETS
    )
    reason: PostgresText = Field(min_length=1, max_length=MAX_FREE_TEXT_LENGTH)
    # hfu-04, read by the addition route only: the vet ordered a dose for a
    # purchase-batch animal still in quarantine (its batch protocol gives its
    # deworming and vaccines). Without it such an addition is refused (409).
    quarantine_acknowledged: StrictBool = False
    # herd-round-deferrals-and-spacing (pa-23 part 4), read by the exclusion
    # route only: OTHER (the default: not found, tag unreadable; owed at the
    # next 1st or 15th session), NOT_ELIGIBLE (the vet's decision, or too
    # young: ends the dose) or NO_DOSE_OWED (the farm owner only: ends the
    # dose). A worm check takes OTHER only; an addition takes the default.
    exclusion_kind: ExclusionKindInStr = "OTHER"

    @model_validator(mode="after")
    def _unique_targets(self) -> "HealthRoundTargetChangeIn":
        if len(set(self.animal_ids)) != len(self.animal_ids):
            raise ValueError("animal_ids must be unique")
        return self


class HealthAnimalOptionOut(BaseModel):
    """Least-privilege animal identity exposed inside health workflows."""

    id: int
    tag_number: str
    name: str | None
    current_bucket: BucketStr
    movement_restricted: bool
    restriction_version: int
    # hfu-04: a purchase batch's animal still in QUARANTINE, whose batch
    # protocol gives its deworming and vaccines. Adding it to a herd round
    # needs quarantine_acknowledged (an animal entered straight into
    # QUARANTINE without a batch has no protocol and is false here).
    in_batch_quarantine: bool = False
    # health-fu-04: the date the farm bought the animal (null for one born on
    # the farm). The health form offers "Given before this animal was bought"
    # only for a dose dated before it, as the record route accepts the flag.
    purchase_date: dt.date | None = None


class HealthAnimalOptionListOut(BaseModel):
    animals: list[HealthAnimalOptionOut]
    total: int
    limit: int
    offset: int


class HealthPurchaseBatchOptionOut(BaseModel):
    """Opaque health-workflow selector; purchase-ledger facts stay private."""

    id: int
    active_quarantine_animal_count: int


class HealthPurchaseBatchOptionListOut(BaseModel):
    batches: list[HealthPurchaseBatchOptionOut]
    total: int
    limit: int
    offset: int


class HealthRepeatCheckIn(StrictInputModel):
    """hfu-10: the event a pen review is for, so the animals already recorded
    with this product on this date (same type) drop out of the review.

    The product is how the sets of an unlinked pen treatment are tracked; it
    is matched without case or surrounding spaces. medicine-register: the
    registered products picked (product_ids) stand for their canonical name,
    whatever order they were picked in; exactly one of the two is sent."""

    model_config = ConfigDict(str_strip_whitespace=True)

    type: HealthEventTypeStr
    date: PastOrTodayDate
    product_name: PostgresText | None = Field(default=None, min_length=1, max_length=120)
    product_ids: list[BoundedId] | None = Field(
        default=None, min_length=1, max_length=MAX_PRODUCTS_PER_RECORD
    )

    @model_validator(mode="after")
    def _one_product(self) -> "HealthRepeatCheckIn":
        if (self.product_name is None) == (self.product_ids is None):
            raise ValueError("repeat_check needs product_name or product_ids, not both")
        if self.product_ids is not None and len(set(self.product_ids)) != len(self.product_ids):
            raise ValueError("product_ids names a medicine twice")
        return self


class HealthBulkTargetIn(StrictInputModel):
    """Bucket/batch selector used to preview one immutable target snapshot."""

    scope: Literal["bucket", "batch"]
    bucket: "BucketStr | None" = None
    purchase_batch_id: BoundedId | None = None
    task_id: BoundedId | None = None
    # Herd-round preview selects one programme component at a time, so
    # previously dosed/excluded animals never reappear in the reviewed set.
    round_component: PostgresText | None = Field(default=None, max_length=120)
    # health-05: a herd round's pen may hold more uncovered animals than one
    # reviewed set may carry (MAX_BULK_BUCKET_TARGETS). With allow_partial a
    # started herd round's preview returns the first set of them in animal-id
    # order, with has_more, instead of refusing the pen. Coverage is
    # cumulative, so the next preview is the next set; no cursor is needed.
    # Any other duty keeps the exact whole-scope snapshot (and its 409 above
    # the cap). hfu-10: so does an unlinked bucket review, unless it names
    # the event it is for (repeat_check), whose recorded sets drop out the
    # same way.
    allow_partial: StrictBool = False
    # hfu-10, an unlinked bucket review only: leave out the animals already
    # recorded with this type and product on this date, and count them.
    repeat_check: HealthRepeatCheckIn | None = None
    # hfu-10: list those animals too, for a real second dose the same day.
    # Nothing then drops out of a next review, so it is one whole set (no
    # allow_partial): in sets, every review would list the same first 250.
    include_same_day_repeats: StrictBool = False
    # health-fu-03, a linked duty's review only: the date the record will
    # carry (the form's date box). A batch duty's review then leaves out, or
    # marks, only the doses dated up to it (the record route reads the same
    # window), and the pregnancy marks are read on it. Omitted: the farm's
    # today.
    event_date: PastOrTodayDate | None = None
    # herd-round-deferrals-and-spacing: a linked duty's review only, the day
    # the doses are given when later than event_date (the record's
    # dosed_on): the deferrals are judged on it (R24).
    dosed_on: PastOrTodayDate | None = None
    # An unlinked pen or batch review of a VACCINE record: the record's facts,
    # so the review leaves out the goats the one deferral rule defers on its
    # dose day and lists them in ``deferred`` (R22). Omitted (an old client):
    # nobody is left out, and the writer refuses a deferred goat (409).
    vaccine: "VaccineReviewIn | None" = None
    # quarantine-v2 round B: the open quarantine treatment duty, or tick
    # re-treat, the record is for (the pen form opened from it, ``duty=<id>``).
    # The review lists its goats still in the pen, less those left out of it
    # (``treats_left_out``) and those already treated.
    # The duty closes with its own Done; the record is not linked to it.
    treats_task_id: BoundedId | None = None
    # quarantine-v2 round B, repair 7: the TREATMENT an unlinked batch review is
    # for (a pen's says it with repeat_check), so whoever somebody left out of
    # it in quarantine is named (``treats_left_out_before``).
    treatment_check: HealthRepeatCheckIn | None = None

    @model_validator(mode="after")
    def _one_target(self) -> "HealthBulkTargetIn":
        if self.scope == "bucket":
            if self.bucket is None:
                raise ValueError("bucket is required for bucket scope")
            if self.purchase_batch_id is not None:
                raise ValueError("purchase_batch_id only applies to batch scope")
        else:
            if self.purchase_batch_id is None:
                raise ValueError("purchase_batch_id is required for batch scope")
            if self.bucket is not None:
                raise ValueError("bucket only applies to bucket scope")
        if self.round_component is not None and self.task_id is None:
            raise ValueError("round_component requires a linked herd duty")
        if self.treats_task_id is not None and (self.scope != "bucket" or self.task_id is not None):
            raise ValueError("treats_task_id applies only to a pen review with no linked duty")
        if self.treatment_check is not None and (
            self.scope != "batch"
            or self.task_id is not None
            or self.treatment_check.type != "TREATMENT"
        ):
            raise ValueError("treatment_check applies only to a batch's treatment, no linked duty")
        if (self.repeat_check is not None or self.include_same_day_repeats) and (
            self.scope != "bucket" or self.task_id is not None
        ):
            # A linked duty's own evidence (round coverage, the batch's exact
            # quarantine set) already decides who is reviewed.
            raise ValueError("repeat_check applies only to a bucket review with no linked duty")
        if self.include_same_day_repeats:
            if self.repeat_check is None:
                raise ValueError("include_same_day_repeats requires repeat_check")
            if self.allow_partial:
                raise ValueError(
                    "include_same_day_repeats is reviewed as one whole set, without allow_partial"
                )
        if self.allow_partial and self.task_id is None and self.repeat_check is None:
            raise ValueError(
                "allow_partial requires a linked herd duty, or repeat_check for a bucket review"
            )
        if self.event_date is not None and self.task_id is None:
            raise ValueError("event_date applies only to a linked duty's review")
        if self.dosed_on is not None:
            if self.task_id is None:
                raise ValueError("dosed_on applies only to a linked duty's review")
            if self.event_date is None or not (
                self.event_date
                < self.dosed_on
                <= self.event_date + dt.timedelta(days=DOSED_ON_MAX_LAG_DAYS)
            ):
                raise ValueError(DOSED_ON_RANGE_DETAIL)
        if self.vaccine is not None and self.task_id is not None:
            raise ValueError("vaccine applies only to an unlinked review")
        return self


class VaccineReviewIn(StrictInputModel):
    """herd-round-deferrals-and-spacing: the VACCINE record an unlinked pen
    or batch review is for (R22, D6 (c)): its date, the day the doses are
    given when later (dosed_on), and what it gives (its schedule template,
    target, typed product or registered products: at most one product
    form, as HealthRepeatCheckIn reads them)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    date: PastOrTodayDate
    dosed_on: PastOrTodayDate | None = None
    schedule_template_name: PostgresText | None = Field(default=None, max_length=120)
    disease_target: PostgresText | None = Field(default=None, max_length=120)
    product_name: PostgresText | None = Field(default=None, min_length=1, max_length=120)
    product_ids: list[BoundedId] | None = Field(
        default=None, min_length=1, max_length=MAX_PRODUCTS_PER_RECORD
    )

    @model_validator(mode="after")
    def _shape(self) -> "VaccineReviewIn":
        if self.product_name is not None and self.product_ids is not None:
            raise ValueError("Send product_ids or product_name, not both")
        if self.product_ids is not None and len(set(self.product_ids)) != len(self.product_ids):
            raise ValueError("product_ids names a medicine twice")
        if self.dosed_on is not None and not (
            self.date < self.dosed_on <= self.date + dt.timedelta(days=DOSED_ON_MAX_LAG_DAYS)
        ):
            raise ValueError(DOSED_ON_RANGE_DETAIL)
        return self


class AlreadyDosedOut(BaseModel):
    """A batch animal that already had a protocol duty's vaccine (hfu-17),
    or (quarantine-v2) an earlier drench: left_out false keeps and marks her
    (a drench step, an ET + TT step, a booster step's dose from another
    list)."""

    animal_id: int
    animal_tag: str
    component: str
    # The latest such dose, on or after the purchase date.
    date: dt.date
    left_out: bool
    # quarantine-v2: a drench mark's product as it was recorded.
    product_name: str | None = None


class BatchDutyNotListedOut(BaseModel):
    """quarantine-v2: a goat of the batch a protocol step's list leaves out
    on the record's dose day, and why (services/quarantine_steps
    batch_duty_list). ``date``: the dose or record that answered it, or the
    day she reaches the age or booster (None: no first dose yet)."""

    animal_id: int
    animal_tag: str
    # A plain string (round A, repair 1): later rounds add reasons, and a
    # client renders an unknown one with its generic line.
    reason: str = Field(
        description=(
            "Why the step's list leaves her out (services/quarantine_steps "
            "NOT_LISTED_REASONS): BELOW_AGE, NOT_APPLICABLE, BELOW_DRENCH_AGE, "
            "FULL_COMBINATION, ALREADY_DOSED, BOOSTER_NOT_DUE or COURSE_COMPLETE; "
            "a client shows an unknown value with its generic line."
        )
    )
    component: str | None = None
    date: dt.date | None = None


class RecentDoseOut(BaseModel):
    """health-fu-02: a pen-set review's animal that already has the product
    recorded (same type) within 7 days of the review's date, before or after
    it."""

    animal_id: int
    # The latest such dose, and the product name as it was recorded.
    date: dt.date
    product_name: str


class EarlyRepeatOut(BaseModel):
    """quarantine-v2 round B: a goat in the quarantine shed whose last dose of
    the same kind is under 14 days from the review's date, and the next good
    day."""

    animal_id: int
    animal_tag: str
    kind: Literal["ACARICIDE", "IVERMECTIN_INJECTION", "DIMINAZENE", "IMIDOCARB"]
    last_on: dt.date
    next_on: dt.date


class SameDayOtherProductOut(BaseModel):
    """health-fu-02: a pen-set review's animal with another product of the
    same type recorded on the review's date (set 2 typed another way)."""

    animal_id: int
    product_name: str


# health-fu-03: an ET repeat is either ordered by the vet or already given
# without the vet's order, never both (HealthEventIn).
ET_REPEAT_BOTH_ANSWERS_DETAIL = (
    "Choose one: et_repeat_acknowledged (the vet ordered another ET dose) or "
    "et_repeat_already_given (it was given without the vet's order)"
)


class EtDoseOut(BaseModel):
    """health-fu-03: a listed animal with an ET-giving dose (the herd's ET or
    the pre-kidding ET + TT) within 14 days of the review's date, before or
    after it (the dose nearest that date). A record giving ET then needs
    et_repeat_acknowledged (the vet ordered another dose) or
    et_repeat_already_given (it was given without the vet's order)."""

    animal_id: int
    animal_tag: str
    date: dt.date


class DrenchVaccineGapOut(BaseModel):
    """health-08-worm-checks (register H08-GAP): a listed animal whose drench
    and PPR, Goat Pox, FMD, HS or CCPP dose would be less than 7 days apart,
    in either order: the nearest such record of the other kind, before or
    after the reviewed record's date. A soft warning, never a block."""

    animal_id: int
    animal_tag: str
    date: dt.date
    # What that record was: a drench (any DEWORMING record, or a record of
    # any type whose product names ivermectin, doramectin or moxidectin), or
    # a vaccine dose of one of those five programmes.
    kind: Literal["DRENCH", "VACCINE"]
    # The drench's product as recorded (none when it named none), or the
    # programme the vaccine dose gave.
    name: str | None = None


class DrenchGapCheckOut(BaseModel):
    """health-08-worm-checks: GET /api/health/events/drench-gap-check, for a
    one-animal record before it is saved: ``applies`` when the record is a
    drench or a PPR, Goat Pox, FMD, HS or CCPP dose, and the animal's records
    of the other kind less than 7 days from its date (DrenchVaccineGapOut).
    Only a warning: the record route never refuses for it."""

    applies: bool
    drench_vaccine_gaps: list[DrenchVaccineGapOut] = []


class ProtocolNextDueOut(BaseModel):
    """dated-repeats-and-young-stock-guards (register KNOWN-GAP, CAL-ET-HS):
    the farm protocol's next ET date the record route stores on this
    animal's dose when no next-due date is typed (services/health.
    et_protocol_next_dues), always the 1st of a month. ``group`` 'finisher'
    (a meat male: 3 months after the dose completing his course, then every
    4) or 'grower' (a young female: every 4); ``basis`` 'course' counts
    ``months`` from the dose, 'early_course' is the month the kid turns
    ``age_months`` (an ET course given in its first weeks, owner sign-off
    R30). ``authority`` is the stored next-due authority."""

    animal_id: int
    animal_tag: str
    next_due_date: dt.date
    group: Literal["finisher", "grower"]
    authority: str
    basis: Literal["course", "early_course"]
    months: int | None = None
    age_months: int | None = None


class FmdDoseNearOut(BaseModel):
    """dated-repeats-and-young-stock-guards (register CAL-FMD (3), read either
    way round: owner research item R33): an animal's live FMD dose less than
    7 days from this ET, ET + TT, tetanus or Black Quarter record's dose day,
    before or after it (the nearest one). Only a warning, never a refusal:
    the one deferral rule keeps FMD a week after a clostridial dose, and this
    marks the other order."""

    animal_id: int
    animal_tag: str
    date: dt.date


class ClostridialDoseAfterOut(BaseModel):
    """dated-repeats-and-young-stock-guards repair 1 (register CAL-FMD (3) in
    the FMD record's direction, owner research item R40): an animal's live
    ET, ET + TT, tetanus or Black Quarter dose 1 to 6 days after this FMD
    record's dose day (the nearest one), and the programme it gave. Only a
    warning, never a refusal."""

    animal_id: int
    animal_tag: str
    date: dt.date
    programme: str


class LiveDoseNearOut(BaseModel):
    """dated-repeats-and-young-stock-guards repair 1 (owner research items
    R35, R38): an animal's live PPR or Goat Pox dose 1 to 27 days from this
    PPR or goat pox record's dose day, before or after it, not on it (the
    nearest one), and the programme it gave: two live vaccines are given in
    one handling or at least 4 weeks apart. Only a warning, never a
    refusal."""

    animal_id: int
    animal_tag: str
    date: dt.date
    programme: str


class EtRepeatCheckOut(BaseModel):
    """health-fu-03: GET /api/health/events/et-repeat-check, for a one-animal
    vaccine record before it is saved (and before the dose is given): the
    ET dose the record route would refuse it for (ET_REPEAT), or an empty
    list. The form then shows the mark and asks whether the vet ordered
    another dose or it was already given.

    dated-repeats-and-young-stock-guards: ``protocol_next_due``, the farm
    protocol's date the record would store when no next-due date is typed
    (None: the record gets none, e.g. a lone first dose or an animal outside
    the protocol's groups). The form shows it as a hint.

    Repair 1: the spacing warnings (``fmd_doses_near``,
    ``clostridial_doses_after``, ``live_doses_near``) are set whatever
    ``gives_et`` says, each read from the record's own programmes by the
    evidence rule on its dose day (``dosed_on`` when given), and never
    refuse."""

    gives_et: bool
    recent_et_doses: list[EtDoseOut] = []
    protocol_next_due: ProtocolNextDueOut | None = None
    # dated-repeats-and-young-stock-guards (R33): this goat's FMD dose less
    # than 7 days from the record's dose day, either side, for a record giving
    # ET, ET + TT, tetanus or Black Quarter (a warning only). Repair 1 (R40):
    # set whatever gives_et says, as are the two lists below.
    fmd_doses_near: list[FmdDoseNearOut] = []
    # Repair 1 (R40): for an FMD record, this goat's clostridial dose 1 to 6
    # days after its dose day (a warning only).
    clostridial_doses_after: list[ClostridialDoseAfterOut] = []
    # Repair 1 (R38): for a PPR or goat pox record, this goat's other live
    # PPR or goat pox dose 1 to 27 days from its dose day (a warning only).
    live_doses_near: list[LiveDoseNearOut] = []


class TreatmentLeftOutOut(BaseModel):
    """A goat left out of the quarantine treatment duty under review, the
    reason, and the day she alone is asked again (None: not again by this
    duty). ``on``: the day somebody left her out."""

    animal_id: int
    animal_tag: str
    reason: str
    again_on: dt.date | None = None
    on: dt.date | None = None


class HealthBulkTargetPreviewOut(BaseModel):
    scope: Literal["bucket", "batch"]
    bucket: "BucketStr | None"
    purchase_batch_id: int | None
    task_id: int | None
    round_component: str | None = None
    target_animal_ids: list[int]
    target_animals: list[AnimalIdentityOut]
    # Age (completed months on the farm's business date) per target animal, index-aligned with
    # target_animal_ids/target_animals: a herd round's age-sensitive rules (first-dose windows,
    # withdrawal floors) were invisible at review time before this existed.
    target_animal_ages_months: list[int | None] = []
    target_count: int
    max_targets: int = MAX_BULK_HEALTH_TARGETS
    # health-05, set by an allow_partial herd-round preview only: whether more
    # animals in this scope still need the component after this set, and how
    # many need it in all (this set included). matching_count is None for a
    # whole-scope preview, and when more animals match than the preview counts
    # (MAX_PARTIAL_PREVIEW_MATCH_COUNT): an unknown total, never a wrong one.
    has_more: bool = False
    matching_count: int | None = None
    # hfu-10, set by a review with repeat_check (and not
    # include_same_day_repeats): how many active animals in the pen already
    # have this product recorded for this type and date, and were left out.
    # None when more are left out than the preview counts
    # (MAX_PARTIAL_PREVIEW_MATCH_COUNT): an unknown count, never a wrong one.
    already_recorded_count: int | None = 0
    # hfu-04, set by a herd-round preview only (whole-scope or a set): for
    # each target animal, index-aligned with target_animals, the other open
    # rounds that still ask it for round_component, then (hfu-17, kind
    # "batch") its batch protocol duties that also give it. Empty for any
    # other review.
    target_animal_also_asked_by: list[list[RoundAskOut]] = []
    # hfu-17, set by a linked batch protocol duty's review only: the batch's
    # quarantine animals that already had the duty's vaccine since arrival
    # (a dose the vet ordered through a herd round, a camp dose). left_out
    # true: a single-programme duty leaves them out of target_animal_ids,
    # and the writer accepts the set without them. left_out false: the
    # ET + Tetanus duty keeps them listed for its tetanus (ask the vet).
    already_dosed: list[AlreadyDosedOut] = []
    # quarantine-v2, set by a linked batch protocol step's review: every goat
    # of the batch in quarantine its list leaves out and why (an age not yet
    # reached, a full quarantine drench already given, a dose already given,
    # a booster not yet due or a course complete), in animal-id order. The
    # writer accepts the reviewed set without them.
    not_listed: list[BatchDutyNotListedOut] = []
    # quarantine-v2 round A, repair 1 (INV2), set by a linked batch protocol
    # step's review on or after its due date: true when its empty set closes
    # it with no dose (quarantine_steps.closes_without_dose: nobody left on
    # its list once deferred goats are out, and some goat of its scope was
    # left out). The health page reads it.
    closes_without_dose: bool = Field(
        default=False,
        description="The linked batch step's empty set closes it with no dose.",
    )
    # health-fu-02, set by a review with repeat_check (and not
    # include_same_day_repeats), for the animals it lists (animal-id order):
    # those with the same type and product recorded within 7 days of its
    # date, before or after it (each one's latest such dose), and those with
    # another product of the same type recorded on its date (one row per
    # animal and product).
    # The first needs recent_dose_acknowledged on the write; the second is
    # only reported.
    recent_doses: list[RecentDoseOut] = []
    same_day_other_products: list[SameDayOtherProductOut] = []
    # quarantine-v2 round B: listed goats of the quarantine shed the record
    # would treat again under 14 days after their last dose of the same kind:
    # the write needs recent_dose_acknowledged for them too.
    early_repeats: list[EarlyRepeatOut] = []
    # quarantine-v2 round B, set by a review with treats_task_id: the goats
    # that duty leaves out. Its goats already treated are not listed again.
    treats_left_out: list[TreatmentLeftOutOut] = []
    # Repair 6: the listed goats somebody left out of an earlier treatment
    # (``on``, with the reason): this one asks about them again. A form starts
    # without their tick: they are treated, or left out of this one too. Repair 7:
    # a review for no duty names here whoever is left out of the treatment its
    # ``repeat_check`` or ``treatment_check`` gives, or put off to a day
    # (``again_on``).
    treats_left_out_before: list[TreatmentLeftOutOut] = []
    # Repair 7: an unlinked batch review that does not say what it gives:
    # somebody left one of these goats out of a quarantine treatment. For a
    # TREATMENT the client asks again with ``treatment_check``.
    leave_outs_stand: bool = False
    # health-fu-03, set by a linked batch protocol duty's review and a herd
    # deworming or ET round's pen review: the listed does with an open pregnancy
    # on the dose day that the list's doses concern (PregnancyNoteOut), in
    # listed order. Nobody is left out for it: the vet decides.
    pregnancy_notes: list[PregnancyNoteOut] = []
    # health-fu-03, set by a review whose record gives ET (a herd round's ET
    # component, the quarantine's ET + Tetanus duty, a pen-set review of a
    # vaccine whose product names ET): the listed animals with an ET dose
    # within 14 days of its date, in listed order. The record then needs
    # et_repeat_acknowledged or et_repeat_already_given; the client asks
    # which before dosing.
    recent_et_doses: list[EtDoseOut] = []
    # dated-repeats-and-young-stock-guards, set by the same reviews (a record
    # giving ET), in listed order: the listed animals whose dose the record
    # route dates by the farm protocol when no next-due date is typed
    # (ProtocolNextDueOut). The form shows the pen hint while the date is
    # empty; a date typed for the pen is every animal's (the vet's).
    protocol_next_dues: list[ProtocolNextDueOut] = []
    # dated-repeats-and-young-stock-guards (R33), set by a review whose record
    # gives ET, ET + TT, tetanus or Black Quarter (repair 1: read by the
    # evidence rule from its round parts, batch duty or record, on its dose
    # day): the listed animals with a live FMD dose less than 7 days from it,
    # either side, in listed order. Only a warning.
    fmd_doses_near: list[FmdDoseNearOut] = []
    # Repair 1 (R40), set by a review whose record gives FMD: the listed
    # animals with a clostridial dose 1 to 6 days after its dose day. Only a
    # warning.
    clostridial_doses_after: list[ClostridialDoseAfterOut] = []
    # Repair 1 (R38), set by a review whose record gives PPR or goat pox: the
    # listed animals with another live PPR or goat pox dose 1 to 27 days from
    # its dose day. Only a warning.
    live_doses_near: list[LiveDoseNearOut] = []
    # health-08-worm-checks (H08-GAP), set by a review whose record is a
    # drench (a herd worm check's, the quarantine's day-4 duty, a pen-set
    # review of a DEWORMING record or a macrocyclic-lactone product) or a PPR,
    # Goat Pox, FMD, HS or CCPP dose (a herd round's, a batch duty's, a
    # pen-set review whose product names one): the listed animals with a
    # record of the other kind less than 7 days from its date, in listed
    # order. Only a warning: nothing is left out or refused for it.
    drench_vaccine_gaps: list[DrenchVaccineGapOut] = []
    # herd-round-deferrals-and-spacing (R22): the goats of this scope the one
    # deferral rule leaves out on the review's dose day (a herd round's stored
    # rows dated on or before it and today's live reasons; a batch duty's; an
    # unlinked review's with ``vaccine``), each with why and when her dose is
    # owed. They are not in target_animal_ids; a record naming one is refused
    # (409 VACCINE_DEFERRED) unless vaccine_deferral_given_ids names her.
    # Every vaccine review also shows the farm's open disease holds.
    deferred: list[VaccineDeferralOut] = []
    open_disease_holds: list[DiseaseHoldOut] = []
    open_disease_hold_count: int = 0


class FitnessMarkIn(StrictInputModel):
    """POST /api/health/fitness-marks (herd-round-deferrals-and-spacing, R8):
    'Not fit today' for these goats, on a vaccine duty (a herd round, a
    purchase batch's protocol duty, her own duty) or none (a one-animal form,
    an unlinked review). The signs (register Q17 decision 6), the rectal
    temperature taken (30.0-45.0 °C, one decimal; 40.0 or more is a fever)
    and a note."""

    model_config = ConfigDict(str_strip_whitespace=True)

    task_id: BoundedId | None = None
    animal_ids: list[BoundedId] = Field(min_length=1, max_length=MAX_BULK_BUCKET_TARGETS)
    signs: list[FitnessSignStr] = Field(min_length=1, max_length=5)
    temperature_c: float | None = Field(default=None, ge=30.0, le=45.0)
    note: PostgresText | None = Field(default=None, min_length=1, max_length=MAX_FREE_TEXT_LENGTH)

    @model_validator(mode="after")
    def _shape(self) -> "FitnessMarkIn":
        if len(set(self.animal_ids)) != len(self.animal_ids):
            raise ValueError("animal_ids must be unique")
        if len(set(self.signs)) != len(self.signs):
            raise ValueError("signs names a sign twice")
        if self.temperature_c is not None and round(self.temperature_c, 1) != self.temperature_c:
            raise ValueError("temperature_c has one decimal place")
        return self


class FitnessMarkVoidIn(StrictInputModel):
    """POST /api/health/fitness-marks/{id}/void: why the mark is wrong."""

    model_config = ConfigDict(str_strip_whitespace=True)

    reason: PostgresText = Field(min_length=1, max_length=255)


class FitnessMarkSummaryOut(BaseModel):
    """A stored 'Not fit today' mark (herd-round-deferrals-and-spacing)."""

    id: int
    animal_id: int
    animal_tag: str = ""
    task_id: int | None = None
    marked_on: dt.date
    signs: list[str]
    temperature_c: float | None = None
    note: str | None = None
    recorded_by_id: int
    recorded_at: dt.datetime
    voided_at: dt.datetime | None = None
    voided_by_id: int | None = None
    void_reason: str | None = None
    # Whether the viewer may void this mark now: health.manage, and the farm
    # owner on any day or its recorder on the farm day it was recorded; set on
    # every response that carries marks (an older server's marks read false).
    can_void: bool = False


class FitnessMarkListOut(BaseModel):
    """GET /api/health/fitness-marks: the farm's open (non-voided) 'Not fit
    today' marks of these goats from the last 14 days, newest first, each
    with whether the viewer may void it (R29: every surface's panel lists
    them, with Void only where can_void)."""

    marks: list[FitnessMarkSummaryOut] = []


class FitnessMarkOut(BaseModel):
    """The marks stored, the deferral rows they wrote on the marked list,
    the round (when the mark was made on one), the vet's review duties a
    second failure added, and whether the killed vaccines (FMD, ET, ET + TT)
    wait for these signs (only a fever or a sick goat stops them)."""

    marks: list[FitnessMarkSummaryOut]
    deferred: list[VaccineDeferralOut] = []
    round: "HealthRoundOut | None" = None
    vet_review_task_ids: list[int] = []
    killed_vaccines_wait: bool = False


class VaccineDeferralCheckIn(StrictInputModel):
    """POST /api/health/events/vaccine-deferral-check: a one-animal record
    before it is saved (herd-round-deferrals-and-spacing, D6 (d))."""

    model_config = ConfigDict(str_strip_whitespace=True)

    animal_id: BoundedId
    # Plain dates: a day after the farm's today answers applies=false (the
    # writer refuses it), never 422.
    date: dt.date | None = None
    dosed_on: dt.date | None = None
    type: HealthEventTypeStr
    task_id: BoundedId | None = None
    schedule_template_name: PostgresText | None = Field(default=None, max_length=120)
    disease_target: PostgresText | None = Field(default=None, max_length=120)
    product_name: PostgresText | None = Field(default=None, max_length=120)
    product_ids: list[BoundedId] | None = Field(
        default=None, min_length=1, max_length=MAX_PRODUCTS_PER_RECORD
    )


class VaccineDeferralCheckOut(BaseModel):
    """``applies``: a VACCINE record of one of the farm's active animals,
    dated today or earlier; ``deferrals``: why the rule leaves her out on its
    dose day (empty: she may be dosed). The form shows them with the
    'Vaccinated anyway' tick."""

    applies: bool
    deferrals: list[VaccineDeferralOut] = []


class MovementRestrictionActionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    restriction_version: int
    action: Literal["PLACED", "CLEARED"]
    acted_at: dt.datetime
    acted_by_id: int | None
    action_reference: str
    disease_target: str | None
    health_event_id: int | None


class MovementRestrictionHistoryOut(BaseModel):
    animal_id: int
    restriction_version: int
    active: bool
    actions: list[MovementRestrictionActionOut]
    total: int
    limit: int
    offset: int


class ScheduleTemplateOut(BaseModel):
    """One seeded vaccination/deworming programme item.

    ``name`` is the exact value POST /api/health/events accepts as
    ``schedule_template_name`` for a VACCINE/DEWORMING event; nothing else is
    accepted, so clients must choose from this list rather than free-text it.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    timing_note: str | None
    # The event type this template may be attached to (vaccine_templates.event_type,
    # health-07): DEWORMING for the deworming programme, TREATMENT for the
    # anti-coccidial drench, VACCINE for every vaccine.
    event_type: HealthEventTypeStr
    # hfu-16: a next_due_date fewer than this many days after the dose needs
    # next_due_short_acknowledged on POST /api/health/events (the server's
    # own threshold, so the form warns before the 409, never differently).
    next_due_short_gap_days: int
    # hfu-16: a young-stock booster round asks for this programme's booster,
    # so a lone dose's next-due date is the date that round lists it from (a
    # week ahead). Otherwise the date ends the herd rounds' credit.
    booster_round: bool


class ScheduleTemplateListOut(BaseModel):
    templates: list[ScheduleTemplateOut]


class ScheduleRowOut(BaseModel):
    template_id: int
    template_name: str
    timing_note: str | None
    first_due: dt.date | None
    booster_due: dt.date | None
    last_done: dt.date | None
    next_due: dt.date | None
    # health-07 (services/health.schedule_standing): NOT_APPLICABLE is a
    # programme this farm does not run by age for this animal (a
    # CONDITIONAL, TRIGGERED or ADVISORY programme with no dose recorded, or a
    # row past its upper age, the anti-coccidial drench after 6 months). Only
    # a CORE row is ever OVERDUE.
    status: Literal["DONE", "OVERDUE", "UPCOMING", "UNKNOWN", "NOT_APPLICABLE"]
    # health-07 (register H07-TIERS): CORE (due by age and interval),
    # CONDITIONAL (off unless the farm's conditions turn it on), TRIGGERED
    # (after an event or a check, never by elapsed time) or ADVISORY
    # (information only).
    programme_tier: Literal["CORE", "CONDITIONAL", "TRIGGERED", "ADVISORY"] = "CORE"
    # health-07: a dose recorded for this programme was given below its
    # valid age window (the first-dose age less 14 days, 7 for a live
    # vaccine) and does not count; the first dose is still due.
    below_min_age_dose: bool = False


class ScheduleOut(BaseModel):
    animal_id: int
    rows: list[ScheduleRowOut]


# Imported late to break the import cycle: schemas/animals.py imports
# HealthEventOut from this module for AnimalProfileOut (see its bottom).
from .animals import BucketStr  # noqa: E402

# medicine-register: the reference's substance codes (models/
# medicine_reference.RECORDABLE_SUBSTANCES) as an input Literal; outputs are
# plain strings, so a later code never breaks an older client.
SubstanceCode = Literal[
    "fenbendazole",
    "albendazole",
    "triclabendazole",
    "levamisole",
    "tetramisole",
    "ivermectin",
    "moxidectin",
    "doramectin",
    "eprinomectin",
    "abamectin",
    "closantel",
    "rafoxanide",
    "oxyclozanide",
    "niclosamide",
    "toltrazuril",
    "amprolium",
    "cypermethrin",
    "deltamethrin",
    "flumethrin",
    "fenvalerate",
    "permethrin",
    "amitraz",
    "fipronil",
    "chlorpyrifos",
    "coumaphos",
    "diazinon",
    "dichlorvos",
    "malathion",
    "phoxim",
    "trichlorfon",
    "fenthion",
    "propetamphos",
    "ethion",
    "oxytetracycline",
    "tylosin",
    "enrofloxacin",
    "ceftiofur",
    "penicillin",
    "amoxicillin",
    "ampicillin",
    "cloxacillin",
    "doxycycline",
    "chlortetracycline",
    "tetracycline",
    "florfenicol",
    "lincomycin",
    "tilmicosin",
    "tulathromycin",
    "aminoglycoside",
    "sulphonamide",
    "quinolone",
    "cephalosporin",
    "cefalexin",
    "clavulanate",
    "sulbactam",
    "tazobactam",
    "meloxicam",
    "flunixin",
    "buparvaquone",
    "diminazene",
    "imidocarb",
]
MedicineCautionKind = Literal[
    "SALICYLANILIDE_REPEAT",
    "CLOSANTEL_YEARLY_LIMIT",
    "ALBENDAZOLE_FEMALE",
    "LEVAMISOLE_LATE_PREGNANCY",
    "LEVAMISOLE_WITH_ORGANOPHOSPHATE",
    "ORGANOPHOSPHATE",
    "NON_PYRETHROID_ACARICIDE",
    "BAKRID_WITHDRAWAL",
    "DOUBLE_DOSE",
    "ACARICIDE_FAILED",
    "IMIDOCARB_SAME_DAY",
    "TICK_FEVER_PREGNANCY",
    "GOAT_FATAL",
]
# medicine-fu-01: the prescription vocabularies (medicine_reference).
PrescriptionStateStr = Literal["PRESCRIBED", "MISSING", "SELLER"]
JustificationKindStr = Literal["CULTURE", "VET_REASON"]
PRESCRIPTION_MISSING_SELLER_DETAIL = (
    "prescription_missing does not apply to a seller's dose: a seller's dose needs no "
    "prescription here"
)
TICK_CHECK_SCOPE_DETAIL = (
    "tick_check applies only to a pen's or batch's treatment, not to a seller's dose or a "
    "banned drug already given"
)
RESERVE_JUSTIFICATION_PAIR_DETAIL = (
    "reserve_justification_kind and reserve_justification are sent together"
)
# Every caution kind for every animal of the largest batch, plus the record's
# product cautions.
MAX_MEDICINE_ACKNOWLEDGEMENTS = 8 * MAX_BULK_HEALTH_TARGETS + 8
# Every product of the record left out for every animal but one.
MAX_OMITTED_PRODUCTS = 4 * MAX_BULK_HEALTH_TARGETS
DOSED_ON_RANGE_DETAIL = (
    f"dosed_on must be after the record's date and at most {DOSED_ON_MAX_LAG_DAYS} days after it"
)


class MedicineCautionAckIn(StrictInputModel):
    """One medicine caution answered 'Given anyway' (medicine-register)."""

    kind: MedicineCautionKind
    animal_id: BoundedId | None = None


class OmittedProductIn(StrictInputModel):
    """One goat left out of one registered product of a pen or batch record."""

    animal_id: BoundedId
    product_id: BoundedId


class HealthEventIn(StrictInputModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    scope: Literal["animal", "bucket", "batch"] = "animal"
    animal_id: BoundedId | None = None
    bucket: BucketStr | None = None
    purchase_batch_id: BoundedId | None = None
    date: PastOrTodayDate | None = None  # v1: a blank date meant "today"
    type: HealthEventTypeStr
    product_name: PostgresText | None = Field(default=None, max_length=120)
    disease_target: PostgresText | None = Field(default=None, max_length=120)
    dose: PostgresText | None = Field(default=None, max_length=60)
    route: AdministrationRouteStr | None = None  # health_events.route vocabulary
    vet_name: PostgresText | None = Field(default=None, max_length=120)
    cost: NonNegativeMoneyFloat | None = None
    next_due_date: dt.date | None = None
    schedule_template_name: PostgresText | None = Field(default=None, max_length=120)
    # A date manually supplied by a user is only allowed to override the
    # template cadence when they also state the record that authorises it.
    next_due_authority: PostgresText | None = Field(default=None, max_length=120)
    product_lot: PostgresText | None = Field(default=None, max_length=120)
    product_manufactured_on: PastOrTodayDate | None = None
    product_expires_on: dt.date | None = None
    vaccine_valid_until: dt.date | None = None
    certificate_number: PostgresText | None = Field(default=None, max_length=120)
    official_tag_number: PostgresText | None = Field(default=None, max_length=80)
    administered_by: PostgresText | None = Field(default=None, max_length=120)
    withdrawal_until: dt.date | None = None
    suspected_scheduled_disease: StrictBool = False
    authority_notified_at: PastOrTodayDate | None = None
    isolation_started_at: PastOrTodayDate | None = None
    notes: PostgresText | None = Field(default=None, max_length=MAX_FREE_TEXT_LENGTH)
    task_id: BoundedId | None = None  # complete a linked VACCINE/DEWORMING task
    # Required by the route for bucket/batch writes. It is intentionally not
    # schema-required so a missing/stale review snapshot is a domain 409.
    expected_animal_ids: list[BoundedId] | None = Field(
        default=None,
        max_length=MAX_BULK_HEALTH_TARGETS,
    )
    # hfu-10: an unlinked bucket write naming a product is refused (409) when
    # a target animal already has that product recorded for the same type and
    # date, unless this says it is a real second dose the same day.
    same_day_repeat_acknowledged: StrictBool = False
    # health-fu-02: an unlinked bucket write naming a product is refused (409)
    # when a target animal has that product recorded for the same type within
    # 7 days of the event date (before or after it), unless this says the vet
    # ordered the repeat (or the next dose of a course). quarantine-v2 round B:
    # so is any write treating a goat in the quarantine shed under 14 days from
    # her last dose of the same kind (EarlyRepeatOut), one goat's own included.
    # same_day_repeat_acknowledged (a vet-ordered second dose the same day)
    # covers it too.
    recent_dose_acknowledged: StrictBool = False
    # hfu-16: a VACCINE or DEWORMING next_due_date closer to the dose than the
    # programme's earliest booster ask (its booster interval less the cohort
    # lead, at least 14 days) is refused (409) unless this says the vet really
    # set it: the booster rounds read that date as the booster date.
    next_due_short_acknowledged: StrictBool = False
    # hfu-16: the dose was given by the seller before this animal was bought
    # (the seller's card or the vet confirms it). The record may then predate
    # the animal's purchase date (never its birth date) and counts as a
    # normal dose everywhere. See GIVEN_BEFORE_PURCHASE_SCOPE_DETAIL and
    # (health-fu-04: a bought animal, a dose dated before its purchase)
    # GIVEN_BEFORE_PURCHASE_DATE_DETAIL.
    given_before_purchase: StrictBool = False
    # quarantine-v2 (R9 (3), pa-41 (6)): the seller's card was seen for this
    # dose (or its certificate_number is given). A seller's VACCINE dose with
    # neither is kept as history only: it counts for no course, credit or
    # owed dose. Only with given_before_purchase.
    seller_card_seen: StrictBool = False
    # quarantine-v2 (R10): the goats of a linked quarantine drench step that
    # are not drinking today, left out of the record (expected_animal_ids
    # excludes them) and listed on tomorrow's drench catch-up; a goat left
    # out twice running gets the vet's look. Only on a linked quarantine
    # drench step (else 422).
    drench_later_ids: list[BoundedId] | None = Field(
        default=None, max_length=MAX_BULK_HEALTH_TARGETS
    )
    # health-fu-03: a VACCINE record giving ET (Enterotoxaemia (ET) or the
    # pre-kidding ET + TT) is refused (409, reason ET_REPEAT) when a target
    # animal has an ET-giving dose dated within 14 days of the event date,
    # before or after it, unless this says the vet ordered another dose.
    et_repeat_acknowledged: StrictBool = False
    # health-fu-03 (the honest other answer to that refusal): the dose was
    # already given, though no vet ordered another. The record is saved as
    # given, and each such animal gets a HEALTH_CHECK duty for the vet
    # (title_key et_repeat_vet_check, routed to the VET role) naming both
    # dates. Not with et_repeat_acknowledged.
    et_repeat_already_given: StrictBool = False
    # health-06: the vaccines this dose administered, as the operator confirmed
    # them (exact seeded programme names of the linked duty's vaccines; not
    # what the record counts for, services/health.record_programme_names). The
    # health form ticks both vaccines of a combined ET + Tetanus duty, so a
    # disease target the server cannot read (a dash, the name in Telugu) still
    # records the whole combined dose; without them such a target is refused
    # on that duty. A herd round's record confirms one vaccine, or both halves
    # of a combined ET + Tetanus vial. Only with task_id. Omitted: the
    # disease target and schedule template decide, as before.
    schedule_components: list[ScheduleComponentName] | None = Field(
        default=None, min_length=1, max_length=MAX_SCHEDULE_COMPONENTS
    )
    # medicine-register (register CAL-BAKRID B-D, Q18, Q14). The 1-4 farm-
    # registered products given in this handling (medicines on TREATMENT,
    # DEWORMING and VITAMIN, vaccines on VACCINE): the record stores their
    # canonical name, links them and its hold comes from their labels and the
    # goat table. Not with product_name.
    product_ids: list[BoundedId] | None = Field(
        default=None, min_length=1, max_length=MAX_PRODUCTS_PER_RECORD
    )
    # A course recorded once, on its first day (amprolium defaults to 5).
    course_days: Annotated[StrictInt, Field(ge=1, le=MAX_COURSE_DAYS)] | None = None
    # The vet's name and prescription for a withdrawal_until earlier than the
    # medicine rule's date (else 422 WITHDRAWAL_BELOW_RULE).
    withdrawal_authority: PostgresText | None = Field(default=None, min_length=1, max_length=120)
    # Each medicine caution the request answers 'Given anyway' (the vet
    # ordered it, or it was already given): {kind, animal_id}, animal_id null
    # for a product caution. Else 409 MEDICINE_CAUTION.
    medicine_cautions_acknowledged: list["MedicineCautionAckIn"] | None = Field(
        default=None, max_length=MAX_MEDICINE_ACKNOWLEDGEMENTS
    )
    # A banned drug (FSSAI) that was already given: saved, and the animal is
    # held from any sale or cull for 730 days. Else 422 PROHIBITED_MEDICINE.
    prohibited_already_given: StrictBool = False
    # The day the doses were actually given, when later than ``date`` (a pen
    # set saved under an earlier treatment's date): after ``date``, within 30
    # days of it, not after today. Every medicine fact counts from it.
    dosed_on: PastOrTodayDate | None = None
    # A treatment that gave no medicine (a wound cleaned, a hoof trimmed): no
    # hold. Any other record naming no medicine holds the animal 28 days.
    # Never on a treatment filed under a programme or for coccidiosis (422).
    no_medicine_given: StrictBool = False
    # A bucket or batch record with registered medicines (never a
    # vaccination: 422): the animals that did not get one of them (that
    # animal's row links it with given false, and her substances and hold
    # come from what she got). On a deworming record, or the anti-coccidial
    # drench, each keeps a medicine that gives the programme.
    omitted_products: list["OmittedProductIn"] | None = Field(
        default=None, min_length=1, max_length=MAX_OMITTED_PRODUCTS
    )
    # A typed product naming alternatives ("Albendazole/Closantel"): the
    # substance or substances given (every member of a group: not known).
    alternatives_given: list["SubstanceCode"] | None = Field(
        default=None, min_length=1, max_length=8
    )
    # medicine-fu-01 (pa-22 parts 2-3). A row giving an antibiotic, NSAID or
    # tick fever medicine needs the prescribing vet (vet_name, the form's
    # 'Vet') and the prescription's number or date; a reserve (AMEG category
    # B) antibiotic also a culture result (CULTURE: the lab and its report
    # reference) or the vet's written reason (VET_REASON), and only a culture
    # result for a category A combination or a Bakrid-lot male within 42 days
    # of Bakrid. Else 409 PRESCRIPTION_REQUIRED, unless prescription_missing
    # says the medicine was already given without that paperwork: the record
    # is then saved with its hold, its rows marked MISSING, and the vet gets a
    # review duty. Stored only on rows that need them.
    prescription_ref: PostgresText | None = Field(default=None, min_length=1, max_length=120)
    reserve_justification_kind: "JustificationKindStr | None" = None
    reserve_justification: PostgresText | None = Field(default=None, min_length=1, max_length=255)
    prescription_missing: StrictBool = False
    # medicine-fu-01 (pa-27 part 2, OD-7): the tick question of a pen's or
    # batch's acaricide treatment (POST /medicine-check's tick_check says when
    # it is asked): else 422 TICK_CHECK_REQUIRED.
    tick_check: TickCheckIn | None = None
    # herd-round-deferrals-and-spacing (R15): the goats of this VACCINE record
    # the one deferral rule leaves out on its dose day that were vaccinated
    # anyway (a camp team, the vet's order, a dose given before the app left
    # her out). Each is saved with the reasons it overrode
    # (HealthEventOut.deferral_reasons); an unnamed deferred goat refuses the
    # record (409 VACCINE_DEFERRED). Not with a seller's dose.
    vaccine_deferral_given_ids: list[BoundedId] | None = Field(
        default=None, max_length=MAX_BULK_HEALTH_TARGETS
    )

    @model_validator(mode="after")
    def _deferral_given_ids(self) -> "HealthEventIn":
        given = self.vaccine_deferral_given_ids
        if given is None:
            return self
        if self.type != "VACCINE" or self.given_before_purchase:
            raise ValueError(VACCINE_DEFERRAL_GIVEN_SCOPE_DETAIL)
        if len(set(given)) != len(given):
            raise ValueError("vaccine_deferral_given_ids names a goat twice")
        if self.scope == "animal" and given and given != [self.animal_id]:
            raise ValueError(VACCINE_DEFERRAL_GIVEN_NOT_TARGET_DETAIL)
        return self

    @model_validator(mode="after")
    def _prescription_fields(self) -> "HealthEventIn":
        if (self.reserve_justification_kind is None) != (self.reserve_justification is None):
            raise ValueError(RESERVE_JUSTIFICATION_PAIR_DETAIL)
        if self.prescription_missing and self.given_before_purchase:
            raise ValueError(PRESCRIPTION_MISSING_SELLER_DETAIL)
        if self.tick_check is not None and (
            self.type != "TREATMENT"
            or self.scope not in ("bucket", "batch")
            or self.given_before_purchase
            or self.prohibited_already_given
        ):
            raise ValueError(TICK_CHECK_SCOPE_DETAIL)
        return self

    @model_validator(mode="after")
    def _medicine_fields(self) -> "HealthEventIn":
        if self.product_ids is not None:
            if len(set(self.product_ids)) != len(self.product_ids):
                raise ValueError("product_ids names a medicine twice")
            if self.product_name:
                raise ValueError("Send product_ids or product_name, not both")
            if self.alternatives_given is not None:
                raise ValueError("alternatives_given applies only to a typed product name")
        if self.course_days is not None and self.type not in ("TREATMENT", "DEWORMING", "VITAMIN"):
            raise ValueError("course_days applies only to treatment, deworming and vitamin records")
        if self.no_medicine_given and (
            self.type != "TREATMENT"
            or self.product_ids is not None
            or self.product_name
            or self.withdrawal_until is not None
            or self.withdrawal_authority is not None
            or (self.course_days or 1) > 1
        ):
            raise ValueError(
                "no_medicine_given applies only to a treatment that names no medicine and no "
                "withdrawal"
            )
        if self.dosed_on is not None:
            if self.type in ("EXAM", "FECAL_EXAM"):
                raise ValueError("dosed_on does not apply to an exam")
            if self.given_before_purchase or self.prohibited_already_given:
                raise ValueError(
                    "dosed_on does not apply to a seller's dose or a banned drug already given"
                )
            if self.date is not None and not (
                self.date < self.dosed_on <= self.date + dt.timedelta(days=DOSED_ON_MAX_LAG_DAYS)
            ):
                raise ValueError(DOSED_ON_RANGE_DETAIL)
        if self.omitted_products is not None:
            if self.product_ids is None or self.scope == "animal":
                raise ValueError(
                    "omitted_products applies only to a bucket or batch record with product_ids"
                )
            pairs = [(item.animal_id, item.product_id) for item in self.omitted_products]
            if len(set(pairs)) != len(pairs):
                raise ValueError("omitted_products names a pair twice")
        if self.alternatives_given is not None and len(set(self.alternatives_given)) != len(
            self.alternatives_given
        ):
            raise ValueError("alternatives_given names a medicine twice")
        if self.prohibited_already_given and self.product_ids is not None:
            raise ValueError("prohibited_already_given applies only to a typed product name")
        return self

    @model_validator(mode="after")
    def _seller_and_drench_fields(self) -> "HealthEventIn":
        if self.seller_card_seen and not self.given_before_purchase:
            raise ValueError(SELLER_CARD_SEEN_SCOPE_DETAIL)
        if self.drench_later_ids is not None:
            if (
                self.type != "DEWORMING"
                or self.task_id is None
                or self.scope != "batch"
                or self.given_before_purchase
            ):
                raise ValueError(DRENCH_LATER_SCOPE_DETAIL)
            if len(set(self.drench_later_ids)) != len(self.drench_later_ids):
                raise ValueError("drench_later_ids names a goat twice")
        return self

    @model_validator(mode="after")
    def _scope_target_present(self) -> "HealthEventIn":
        if self.given_before_purchase and (
            self.scope != "animal"
            or self.type not in ("VACCINE", "DEWORMING")
            or self.task_id is not None
            or self.cost is not None
            or self.suspected_scheduled_disease
        ):
            raise ValueError(GIVEN_BEFORE_PURCHASE_SCOPE_DETAIL)
        if self.schedule_components is not None:
            if self.task_id is None or self.type not in ("VACCINE", "DEWORMING"):
                raise ValueError(SCHEDULE_COMPONENTS_NEED_DUTY_DETAIL)
            if len(set(self.schedule_components)) != len(self.schedule_components):
                raise ValueError(SCHEDULE_COMPONENTS_TWICE_DETAIL)
        if self.et_repeat_acknowledged and self.et_repeat_already_given:
            raise ValueError(ET_REPEAT_BOTH_ANSWERS_DETAIL)
        if self.scope == "animal" and self.animal_id is None:
            raise ValueError("animal_id is required for animal scope")
        if self.scope == "bucket" and self.bucket is None:
            raise ValueError("bucket is required for bucket scope")
        if self.scope == "batch" and self.purchase_batch_id is None:
            raise ValueError("purchase_batch_id is required for batch scope")
        if self.next_due_date is not None:
            # When `date` is omitted the API resolves it in the farm's IANA
            # timezone; schema validation has no farm context, so that
            # comparison is deliberately deferred to the endpoint.
            if self.date is not None and self.next_due_date <= self.date:
                raise ValueError("next_due_date must be after the health event date")
            # The same immutability argument that caps withdrawal_until: a
            # health event can never be edited, so an unbounded next due date
            # would schedule duties the farm can never correct or cancel. The
            # anchor is the event date (or, when omitted, the farm-resolved
            # date the endpoint re-checks), never "today" — a backdated event
            # legitimately schedules its next dose from when it happened.
            if self.date is not None and (self.next_due_date - self.date).days > (
                MAX_NEXT_DUE_DAYS
            ):
                raise ValueError(
                    f"next_due_date cannot be more than {MAX_NEXT_DUE_DAYS} days "
                    "after the health event date"
                )
            if not self.schedule_template_name or not self.next_due_authority:
                raise ValueError(
                    "next_due_date requires a schedule template and recorded authority"
                )
        if (
            self.product_manufactured_on
            and self.product_expires_on
            and self.product_expires_on < self.product_manufactured_on
        ):
            raise ValueError("product expiry cannot be before manufacture date")
        if self.product_expires_on and self.date and self.product_expires_on < self.date:
            raise ValueError("product expiry cannot predate the health event")
        if (
            self.vaccine_valid_until
            and self.product_expires_on
            and self.vaccine_valid_until > self.product_expires_on
        ):
            raise ValueError("vaccine validity cannot extend beyond product expiry")
        if self.withdrawal_until and self.date:
            if self.withdrawal_until < self.date:
                raise ValueError("withdrawal_until cannot be before the health event date")
            # A health event is immutable and an active withdrawal blocks sale
            # and cull outright, so only checking the lower bound let a
            # mistyped year ("3026") retire the animal from the market for the
            # rest of its life with no correction path. No veterinary
            # withdrawal period comes close to this ceiling.
            if (self.withdrawal_until - self.date).days > MAX_WITHDRAWAL_DAYS:
                raise ValueError(
                    f"withdrawal_until cannot be more than {MAX_WITHDRAWAL_DAYS} days "
                    "after the health event date"
                )
        if self.suspected_scheduled_disease and not self.disease_target:
            raise ValueError("A suspected scheduled disease requires a disease target")
        if not self.suspected_scheduled_disease and (
            self.authority_notified_at is not None or self.isolation_started_at is not None
        ):
            raise ValueError(
                "Authority notification and isolation dates require "
                "suspected_scheduled_disease=true"
            )
        # Reject cross-scope target ids instead of silently
        # ignoring them (v1 dropped a stray animal_id sent with batch scope).
        if self.scope != "animal" and self.animal_id is not None:
            raise ValueError("animal_id only applies to animal scope")
        if self.scope != "batch" and self.purchase_batch_id is not None:
            raise ValueError("purchase_batch_id only applies to batch scope")
        if self.scope != "bucket" and self.bucket is not None:
            raise ValueError("bucket only applies to bucket scope")
        if self.scope == "animal" and self.expected_animal_ids is not None:
            raise ValueError("expected_animal_ids only applies to bucket or batch scope")
        return self


# hfu-09: the reasons a dose a void took away is not asked by any duty.
UnaskReasonStr = Literal[
    "ASK_AGAIN_OFF", "NOT_ASKED_AGAIN", "EXCLUDED", "QUARANTINE", "AGE", "OVER_LIMIT"
]


class HealthEventVoidIn(StrictInputModel):
    """POST /api/health/events/{event_id}/void (hfu-09)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    # Why the record is wrong: kept on the record and in the ledger note.
    reason: PostgresText = Field(min_length=1, max_length=255)
    # "event": this record only; "entry": every live record of its submission.
    scope: Literal["event", "entry"] = "event"
    # Put the vaccines the void leaves owed on a catch-up round. Unticked
    # only when the dose was never needed (a record on the wrong goat).
    ask_again: StrictBool = True
    # Required when a voided record holds a medicine withdrawal through
    # today or later: the void lets the animal be sold before that date.
    lift_withdrawal_acknowledged: StrictBool = False


class HealthEventVoidPreviewIn(StrictInputModel):
    """POST /api/health/events/{event_id}/void-preview (hfu-09)."""

    scope: Literal["event", "entry"] = "event"


class HealthEventUnaskedOut(BaseModel):
    """A dose the void took away that no duty asks for now, and why.

    reason: ASK_AGAIN_OFF (ask_again unticked), NOT_ASKED_AGAIN (deworming,
    a programme that never repeats or a vaccine on no programme: reported,
    never asked again), EXCLUDED (a round's vet exclusion holds),
    QUARANTINE (her batch's quarantine protocol never gives it: not before
    the release unless the vet says so), AGE (too young for its first dose
    yet: the schedule shows when), OVER_LIMIT (past one round's size).
    """

    animal_id: int
    animal_tag: str
    component: str
    reason: UnaskReasonStr


class HealthVoidCatchUpOut(BaseModel):
    """A catch-up round the void puts on the duty board (task_id None in a
    preview). herd_components are asked as the closed herd round that lost
    the dose judged the animal; the others by its own schedule."""

    task_id: int | None
    components: list[str]
    herd_components: list[str]
    animal_ids: list[int]
    animal_tags: list[str]


class HealthVoidClosedDutyOut(BaseModel):
    """A pending vet check about two close ET doses the void closed: one of
    the doses it names was voided."""

    task_id: int
    animal_id: int
    animal_tag: str


class HealthVoidQuarantineDutyOut(BaseModel):
    """A quarantine duty that asks for these goats because of the void
    (task_id None in a preview): what it asks, on which day and for whom."""

    task_id: int | None
    title: str
    title_key: str | None = None
    title_args: dict[str, Any] | None = None
    due_date: dt.date
    animal_ids: list[int]
    animal_tags: list[str]


class HealthEventVoidOut(BaseModel):
    """The voided records and what the void left on the duty board."""

    voided: list[HealthEventOut]
    # The first catch-up round (catch_ups lists every one).
    catch_up_task_id: int | None
    catch_ups: list[HealthVoidCatchUpOut] = Field(default_factory=list)
    unasked: list[HealthEventUnaskedOut]
    vet_checks_closed: list[HealthVoidClosedDutyOut] = Field(default_factory=list)
    # Animals whose voided suspicion's movement restriction stays until it
    # is cleared (POST /api/health/restrictions/{animal_id}/clear).
    restriction_kept_animal_ids: list[int]
    # The entry's expense was voided and re-booked for its live records.
    ledger_adjusted: bool
    # medicine-fu-01: the tick checks the void voided (a marked goat's row or
    # every acaricide row of their entry), their pending recheck, re-treat
    # and buy duties it skipped, the entry's prescription review duties it
    # skipped (no record left without its prescription), and the farm's tick
    # drug before and after.
    tick_checks_voided: list[int] = Field(default_factory=list)
    tick_duties_closed: list[int] = Field(default_factory=list)
    prescription_reviews_closed: list[int] = Field(default_factory=list)
    tick_drug_before: "TickDrugStr | None" = None
    tick_drug_after: "TickDrugStr | None" = None
    # quarantine-v2 round B: the quarantine duties that ask for its goats
    # again because of the void.
    quarantine_duties: list[HealthVoidQuarantineDutyOut] = Field(default_factory=list)


class HealthEventVoidPreviewOut(BaseModel):
    """What POST /void would do for this scope, persisting nothing (hfu-09).

    entry_live_count: the entry's live records before the void (None for a
    record with no entry). withdrawal_until: the latest withdrawal through
    today or later the void would lift (the confirmation is then required).
    unasked assumes ask_again ticked; unasked_without_ask_again unticked.
    quarantine_duties: the quarantine duties that would ask for its goats
    again, ticked; quarantine_duties_without_ask_again those that would even
    unticked (a step of the batch's protocol).
    """

    scope: Literal["event", "entry"]
    target_count: int
    entry_live_count: int | None
    withdrawal_until: dt.date | None
    catch_ups: list[HealthVoidCatchUpOut]
    unasked: list[HealthEventUnaskedOut]
    unasked_without_ask_again: list[HealthEventUnaskedOut]
    vet_checks_closed: list[HealthVoidClosedDutyOut]
    restriction_kept_animal_ids: list[int]
    ledger_adjusted: bool
    tick_checks_voided: list[int] = Field(default_factory=list)
    tick_duties_closed: list[int] = Field(default_factory=list)
    prescription_reviews_closed: list[int] = Field(default_factory=list)
    tick_drug_before: "TickDrugStr | None" = None
    tick_drug_after: "TickDrugStr | None" = None
    quarantine_duties: list[HealthVoidQuarantineDutyOut] = Field(default_factory=list)
    quarantine_duties_without_ask_again: list[HealthVoidQuarantineDutyOut] = Field(
        default_factory=list
    )
