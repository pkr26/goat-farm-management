"""Pydantic schemas for the breeding module."""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .animals import AnimalStatusStr, BucketStr
from .common import (
    MAX_FREE_TEXT_LENGTH,
    BoundedId,
    PastOrTodayDate,
    PostgresText,
    StrictBool,
    StrictInputModel,
    StrictInt,
)

# AI and AI_SEXED stay in the wire vocabulary, reserved for a future AI
# workflow; today the goat-meat protocol is natural cover and
# services.breeding.create_breeding_record rejects both by design (pinned by
# test_ai_methods_refused_for_goats and test_goat_farm_rejects_ai_service).
BreedingMethodValue = Literal["NATURAL", "AI", "AI_SEXED"]


# Whose word a recorded pregnancy is (models.enums.PregnancyConfirmedBy).
PregnancyConfirmedByStr = Literal["SELLER_WORD", "VET", "SCAN"]


class BreedingCreateIn(StrictInputModel):
    doe_id: BoundedId
    # Herd sire for NATURAL service. Required for NATURAL; NULL for AI /
    # AI_SEXED, where the sire is the named semen bull instead.
    buck_id: BoundedId | None = None
    breeding_date: PastOrTodayDate
    method: BreedingMethodValue = "NATURAL"
    # Semen-bull identity (bull name / code from the straw) for AI services.
    semen_sire_name: PostgresText | None = Field(default=None, max_length=120)
    # Accepted for wire compatibility but NOT stored: the cycle index is
    # derived from the doe's own consecutive failed cycles
    # (services.breeding.derived_heat_cycle_number), so the reports'
    # first-cycle metric cannot be inflated by a client that omits or forges
    # it. The bound mirrors ck_breeding_records_heat_cycle.
    heat_cycle_number: Annotated[StrictInt, Field(ge=1, le=99)] = 1
    # quarantine-v2 round B (the owner only): a mating nobody chose, with a
    # goat no service would be recorded for (a fattening male through the
    # fence, a goat with no brucellosis test yet). The record is a fact the
    # drug, vaccine and kidding rules need; no bar changes, and each of the two
    # with no negative brucellosis test is asked for one.
    already_happened: StrictBool = False

    @model_validator(mode="after")
    def _sire_matches_method(self) -> "BreedingCreateIn":
        if self.method == "NATURAL":
            if self.buck_id is None:
                raise ValueError("buck_id is required for a NATURAL service")
            if self.semen_sire_name is not None:
                raise ValueError("semen_sire_name is valid only for AI services")
        return self


class UnrecordedServicePregnancyIn(StrictInputModel):
    """A pregnancy from an off-farm or unrecorded service (breeding-01).

    The doe was bought already in kid, covered by the seller's or a
    neighbour's buck, or (owner only, ``buck_id``) found pregnant by a herd
    buck when an existing herd is onboarded. The record starts confirmed on
    ``confirmed_on`` from ``estimated_service_date``; the expected kidding is
    the estimate + 150 days. A manager may record it only for a doe bought
    in kid (an estimate before her purchase date); anything else, and naming
    a herd buck, is the owner's decision.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    doe_id: BoundedId
    estimated_service_date: PastOrTodayDate
    # The day the pregnancy was confirmed (an arrival scan, or the seller's
    # word checked by the vet): the record's ultrasound result date.
    confirmed_on: PastOrTodayDate
    kid_count: Annotated[StrictInt, Field(ge=1, le=4)] | None = None
    # A herd buck the owner names (any herd status). Mutually exclusive with
    # the off-farm sire fields below.
    buck_id: BoundedId | None = None
    external_sire_note: PostgresText | None = Field(default=None, max_length=120)
    external_sire_breed: PostgresText | None = Field(default=None, max_length=80)
    # quarantine-v2 round B: whose word it is. The seller's (or a neighbour's)
    # never ends the vet's look at arrival; the vet's, or a scan, on or after
    # the arrival check does. Left out: checked by the vet, as documented above
    # (it ends the look only when ``confirmed_on`` is after the check).
    confirmed_by: PregnancyConfirmedByStr | None = None

    @model_validator(mode="after")
    def _one_sire_and_ordered_dates(self) -> "UnrecordedServicePregnancyIn":
        if self.buck_id is not None and (
            (self.external_sire_note or "").strip() or (self.external_sire_breed or "").strip()
        ):
            raise ValueError(
                "Name either a herd buck (buck_id) or the off-farm sire "
                "(external_sire_note / external_sire_breed), not both"
            )
        if self.confirmed_on < self.estimated_service_date:
            raise ValueError("confirmed_on cannot be before estimated_service_date")
        return self


# breeding-04: the three answers of a pregnancy check. INCONCLUSIVE ("not
# sure — check again") keeps the service open and plans a new check.
ScanResultValue = Literal["PREGNANT", "NOT_PREGNANT", "INCONCLUSIVE"]
# The day to check again. A plain date (it lies ahead); its window is the
# service's (schedule_recheck). Aliased because the models below also have a
# field named ``date``, which shadows the type inside their class bodies.
RecheckOnDate = date


class UltrasoundIn(StrictInputModel):
    # breeding-04: the explicit answer. ``pregnant`` is the legacy boolean
    # form of the first two; a client sends either, and both only when they
    # agree (pregnant=true with PREGNANT, false with NOT_PREGNANT).
    result: ScanResultValue | None = None
    pregnant: StrictBool | None = None
    # Optional for backwards compatibility with existing records. When
    # supplied, chronology is enforced against the breeding date; a positive
    # (or INCONCLUSIVE) result additionally cannot predate the service's first
    # planned check (day 32), however a recheck moved the planned check.
    date: PastOrTodayDate | None = None
    # SPEC §BreedingRecord: kid_count_detected is 1/2/3 nullable (SINGLE/TWIN/
    # TRIPLET). The bound is the goat maximum (litters reach 4); the cap is
    # enforced against GOAT_PROFILE by record_ultrasound_result.
    kid_count: Annotated[StrictInt, Field(ge=1, le=4)] | None = None
    # INCONCLUSIVE only: the day to check again (default 14 days after the
    # scan, never after day 60 from the service; services.breeding
    # .schedule_recheck).
    recheck_on: RecheckOnDate | None = None

    @model_validator(mode="after")
    def _one_coherent_answer(self) -> "UltrasoundIn":
        if self.result is None and self.pregnant is None:
            raise ValueError("Give the scan result: PREGNANT, NOT_PREGNANT or INCONCLUSIVE")
        if (
            self.result is not None
            and self.pregnant is not None
            and self.result != ("PREGNANT" if self.pregnant else "NOT_PREGNANT")
        ):
            raise ValueError(
                f"pregnant={str(self.pregnant).lower()} contradicts result={self.result}"
            )
        if self.scan_result != "PREGNANT" and self.kid_count is not None:
            raise ValueError("kid_count is only valid for a pregnant result")
        if self.scan_result != "INCONCLUSIVE" and self.recheck_on is not None:
            raise ValueError("recheck_on is only valid for an INCONCLUSIVE result")
        return self

    @property
    def scan_result(self) -> ScanResultValue:
        """The answer, from ``result`` or the legacy ``pregnant``."""
        if self.result is not None:
            return self.result
        return "PREGNANT" if self.pregnant else "NOT_PREGNANT"


class RecheckIn(StrictInputModel):
    """A pregnancy check that could not tell: check again later (breeding-04)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # The day of the scan that could not tell (default: the farm's today).
    date: PastOrTodayDate | None = None
    # Default 14 days after the scan, never after day 60 from the service.
    recheck_on: RecheckOnDate | None = None
    reason: PostgresText | None = Field(default=None, max_length=MAX_FREE_TEXT_LENGTH)


class CorrectEstimateIn(StrictInputModel):
    """The vet's correction of an ESTIMATED pregnancy (quarantine-v2 round B).

    Either her gestation day as he judged it on ``seen_on``, or that she is not
    pregnant: the estimate was wrong, and nothing was lost.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    gestation_day: Annotated[StrictInt, Field(ge=1, le=160)] | None = None
    not_pregnant: StrictBool = False
    # The day he saw or scanned her.
    seen_on: PastOrTodayDate
    vet_name: PostgresText = Field(min_length=1, max_length=120)
    reason: PostgresText = Field(min_length=1, max_length=MAX_FREE_TEXT_LENGTH)

    @model_validator(mode="after")
    def _one_answer(self) -> "CorrectEstimateIn":
        if self.not_pregnant == (self.gestation_day is not None):
            raise ValueError("Give her gestation day, or say that she is not pregnant")
        return self


PregnancyLossCause = Literal[
    "UNKNOWN",
    "DISEASE",
    "INJURY",
    "NUTRITIONAL",
    "TRAUMA",
    "OTHER",
]
# The Out-side vocabulary adds the server-owned administrative close written
# when an animal leaves the herd with a stale pregnancy (input schemas
# deliberately never accept it).
PregnancyLossCauseWithSystem = Literal[
    "UNKNOWN",
    "DISEASE",
    "INJURY",
    "NUTRITIONAL",
    "TRAUMA",
    "ANIMAL_STATUS_CHANGE",
    "OTHER",
]
BreedingOutcomeStr = Literal[
    "PENDING",
    "CONFIRMED_PREGNANT",
    "FAILED",
    "ABORTED",
    "UNASSESSED",
]
BreedingMethodStr = BreedingMethodValue
# breeding-01: HERD (a herd buck, or a legacy AI record) or EXTERNAL (the
# seller's or a neighbour's buck). Mirrors models.enums.ServiceOrigin.
ServiceOriginStr = Literal["HERD", "EXTERNAL"]


class PregnancyLossIn(StrictInputModel):
    """Auditable facts required to close a confirmed pregnancy as lost."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # ANIMAL_STATUS_CHANGE is intentionally absent: it is a server-owned
    # audit cause emitted only when the animal-status workflow closes a live
    # pregnancy. A user-entered loss must describe an actual observed cause.
    loss_date: PastOrTodayDate
    cause: PregnancyLossCause
    notes: PostgresText | None = Field(default=None, max_length=MAX_FREE_TEXT_LENGTH)


class BreedingRecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    doe_id: int
    buck_id: int | None  # None for AI/AI_SEXED services
    semen_sire_name: str | None
    breeding_date: date
    method: BreedingMethodStr
    heat_cycle_number: int
    ultrasound_date: date | None
    ultrasound_result_date: date | None
    ultrasound_done: bool
    pregnant: bool | None
    kid_count_detected: int | None
    expected_kidding_date: date | None
    # UNASSESSED: the doe left the herd before her pregnancy check, so the
    # service can never be scanned (models.enums.BreedingOutcome).
    outcome: BreedingOutcomeStr
    loss_date: date | None
    loss_cause: PregnancyLossCauseWithSystem | None
    loss_notes: str | None
    loss_recorded_by_id: int | None
    loss_recorded_at: datetime | None
    # Entry timestamp: separates the day the service was keyed in from the (possibly backdated)
    # breeding_date.
    created_at: datetime
    has_kidding: bool = False
    doe_tag: str | None = None
    buck_tag: str | None = None
    # breeding-01: who served her, whether breeding_date is an estimate (a
    # pregnancy recorded from an off-farm or unrecorded service), and what is
    # known about an off-farm buck. Defaults describe an ordinary herd service.
    service_origin: ServiceOriginStr = "HERD"
    service_date_estimated: bool = False
    external_sire_note: str | None = None
    external_sire_breed: str | None = None
    # quarantine-v2 round B: whose word the estimate is (None: an ordinary
    # service, or a record that does not say).
    confirmed_by: PregnancyConfirmedByStr | None = None
    # breeding-01: the doe's pen now. A doe bought in kid can deliver during
    # her purchase quarantine, where she and her kids stay until her batch's
    # release (services.kidding.record_kidding); the kidding dialog tells the
    # crew so instead of sending the litter to the RECOVERY pen.
    doe_current_bucket: BucketStr | None = None


class BreedingCandidateAvailabilityOut(BaseModel):
    """Bounded aggregate readiness context for the breeding history page."""

    eligible_doe_count: int
    eligible_buck_count: int


class BreedingListOut(BaseModel):
    records: list[BreedingRecordOut]
    # Eligibility is mutation-sensitive. A view-only caller receives null;
    # managers receive counts and fetch identities through the paged picker.
    candidate_availability: BreedingCandidateAvailabilityOut | None
    total: int
    limit: int
    offset: int


class BreedingCandidateOut(BaseModel):
    """Minimum animal identity and readiness context needed by breeding pickers."""

    id: int
    tag_number: str
    name: str | None
    age_months: int | None
    latest_weight_kg: float | None
    # A cull-flagged doe is servable by the owner only (create_breeding_record 409s her for every
    # other manager); the picker must show the flag so the operator can skip her instead of filling
    # the form into a rejection.
    cull_candidate: bool = False
    # breeding-02: the day a buck listed for a backdated service (?as_of) left
    # the herd (sold, culled or died). Only services dated before it can be
    # recorded; None for an animal still in the herd.
    departed_on: date | None = None
    # breeding-01: the pregnancy picker (kind=pregnancy_record) needs to know
    # whether a doe was bought (a manager may record a pregnancy only for a
    # doe bought in kid, served before her purchase date) and whether she is
    # still in quarantine (where she stays until her batch's release).
    purchase_date: date | None = None
    current_bucket: BucketStr | None = None
    # breeding-fu-01: the herd-sire picker (kind=herd_sire_of_record) shows
    # whether each male is still in the herd or was sold, culled or died
    # (with departed_on), and the pregnancy dialog warns when a doe would
    # have been very young on the estimated service date, which needs her
    # birth date (the recorded one, else the estimated one).
    status: AnimalStatusStr | None = None
    effective_dob: date | None = None
    # quarantine-v2 round B (IR39): the vet's 'visibly late pregnant' look at the
    # arrival check still stands (kind=pregnancy_record only), so the pregnancy
    # form asks whose word her stage is: the seller's never ends the look.
    looks_late_pregnant: bool = False


class BreedingCandidateListOut(BaseModel):
    candidates: list[BreedingCandidateOut]
    total: int
    limit: int
    offset: int
