"""Wire shapes of the quarantine test samples and results (quarantine-v2
round B): POST /api/health/test-results/samples, .../samples/{id}/results,
.../results/{id}/void, .../samples/{id}/void and GET /api/health/test-results.
Vocabularies mirror models/quarantine_results (tests/test_quarantine_v2_results.py
ties them)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .common import PastOrTodayDate, PostgresText, StrictInputModel

SampleKindStr = Literal[
    "FEC_POOLED",
    "FEC",
    "SERUM",
    "JOHNES_FAECES",
    "BLOOD_SMEAR",
    "SKIN_SCRAPING",
    "PREGNANCY_SCAN",
]
LabTestStr = Literal[
    "FEC",
    "RBPT",
    "IELISA",
    "CFT",
    "JOHNES_PCR",
    "JOHNES_ELISA",
    "BLOOD_SMEAR",
    "SKIN_SCRAPING",
    "PREGNANCY_SCAN",
]
LabResultStr = Literal[
    "POSITIVE", "NEGATIVE", "INCONCLUSIVE", "SAMPLE_FAILED", "PREGNANT", "OPEN", "NOT_SURE"
]
FecMethodStr = Literal["MCMASTER", "MINI_FLOTAC", "FLOTAC", "WISCONSIN"]
ScanRouteStr = Literal["TRANSRECTAL", "TRANSABDOMINAL"]
# R61, DAHD SVTG 4.2 (repair 1): a positive smear's organism.
SmearOrganismStr = Literal["THEILERIA", "BABESIA", "ANAPLASMA", "OTHER"]
PoolAnimalId = Annotated[int, Field(ge=1, le=2_147_483_647)]

MAX_SAMPLE_ROWS = 600
EggCount = Field(default=None, ge=0, le=1_000_000)


class LabResultIn(StrictInputModel):
    """One test's result. A worm count (FEC) is POSITIVE exactly when
    strongyle-type eggs were found and needs its method, the eggs counted and
    the method's multiplication factor (R17); Fasciola and amphistome eggs
    are counted by sedimentation. A scan says its route (unless NOT_SURE),
    and a PREGNANT scan her gestation day."""

    model_config = ConfigDict(str_strip_whitespace=True)

    test: LabTestStr
    result: LabResultStr
    resulted_on: PastOrTodayDate | None = None
    fec_method: FecMethodStr | None = None
    multiplication_factor: int | None = Field(default=None, ge=1, le=100)
    eggs_counted: int | None = Field(default=None, ge=0, le=1_000_000)
    strongyle_epg: int | None = EggCount
    nematodirus_epg: int | None = EggCount
    trichuris_epg: int | None = EggCount
    moniezia_epg: int | None = EggCount
    amphistome_epg: int | None = EggCount
    fasciola_epg: int | None = EggCount
    opg: int | None = EggCount
    sedimentation_done: bool = False
    scan_route: ScanRouteStr | None = None
    gestation_day: int | None = Field(default=None, ge=1, le=160)
    kid_count: int | None = Field(default=None, ge=1, le=5)
    # Repair 5 (IR40): 'Is 35 days right?' answered yes: the scan puts her much
    # earlier in pregnancy than her record or the arrival check, and was
    # checked. Without it the scan is saved and dates nothing.
    gestation_confirmed: bool = False
    # A positive blood smear's organism (Theileria, Babesia, Anaplasma or
    # other; null: not named): the tick-fever treatment's evidence matches it.
    smear_organism: SmearOrganismStr | None = None
    lab_reference: PostgresText | None = Field(default=None, max_length=255)
    note: PostgresText | None = Field(default=None, max_length=500)


class SampleRowIn(StrictInputModel):
    """One row of the samples form: a goat's sample, the batch's pooled dung
    sample (``animal_id`` null, ``pool_animal_ids`` its goats), the owner's
    priced Johne's pool of 2 to 5 goats, or 'no sample today'
    (``no_sample_reason``). ``tests`` defaults to what the duty asks;
    ``results`` records a result at once (an on-farm scan or RBPT)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    animal_id: int | None = Field(default=None, ge=1, le=2_147_483_647)
    kind: SampleKindStr
    tests: list[LabTestStr] = Field(default_factory=list, max_length=4)
    pot_number: PostgresText | None = Field(default=None, max_length=40)
    pool_animal_ids: list[PoolAnimalId] = Field(default_factory=list, max_length=10)
    # Kept frozen until a lab is found (OD-19 part 9): the owner's choice only.
    stored_frozen: bool = False
    no_sample_reason: PostgresText | None = Field(default=None, min_length=1, max_length=500)
    # A pooled dung sample taken on the drench day itself (R4 'before any
    # drench'): whether it was taken before the drench. Asked, never guessed
    # (422 POOL_BEFORE_DRENCH_REQUIRED without an answer).
    taken_before_drench: bool | None = None
    results: list[LabResultIn] = Field(default_factory=list, max_length=4)


class GoatScoreIn(StrictInputModel):
    """The day-30 visit's eyelid (FAMACHA) and body score of one goat."""

    animal_id: int = Field(ge=1, le=2_147_483_647)
    famacha: int | None = Field(default=None, ge=1, le=5)
    bcs: Decimal | None = Field(default=None, ge=1, le=5, max_digits=2, decimal_places=1)


class SamplesIn(StrictInputModel):
    """The samples form of one duty (a SAMPLES_FORM quarantine step or the
    herd's herd_test_sample duty). The day-30 vet visit also says whether the
    males were still penned apart (``sexes_apart``) and may score goats; its
    answer alone (no rows) puts a voided one right, on the voided visit's own
    day unless ``sampled_on`` says another."""

    task_id: int = Field(ge=1, le=2_147_483_647)
    sampled_on: PastOrTodayDate | None = None
    rows: list[SampleRowIn] = Field(default_factory=list, max_length=MAX_SAMPLE_ROWS)
    sexes_apart: bool | None = None
    scores: list[GoatScoreIn] = Field(default_factory=list, max_length=MAX_SAMPLE_ROWS)


class ResultsIn(StrictInputModel):
    results: list[LabResultIn] = Field(min_length=1, max_length=4)


class VoidIn(StrictInputModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    reason: PostgresText = Field(min_length=1, max_length=255)


class LabResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sample_id: int
    test: str
    result: str
    resulted_on: date
    fec_method: str | None = None
    multiplication_factor: int | None = None
    eggs_counted: int | None = None
    strongyle_epg: int | None = None
    nematodirus_epg: int | None = None
    trichuris_epg: int | None = None
    moniezia_epg: int | None = None
    amphistome_epg: int | None = None
    fasciola_epg: int | None = None
    opg: int | None = None
    sedimentation_done: bool = False
    scan_route: str | None = None
    gestation_day: int | None = None
    kid_count: int | None = None
    gestation_confirmed: bool = False
    smear_organism: str | None = None
    lab_reference: str | None = None
    note: str | None = None
    recorded_at: datetime
    voided_at: datetime | None = None
    void_reason: str | None = None
    can_void: bool = False


class LabSampleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    animal_id: int | None = None
    animal_tag: str | None = None
    purchase_batch_id: int | None = None
    task_id: int | None = None
    kind: str
    sampled_on: date
    pot_number: str | None = None
    pool_animal_ids: list[int] = Field(default_factory=list)
    tests_requested: list[str] = Field(default_factory=list)
    stored_frozen: bool = False
    # Repair 5: a pooled sample of the drench day (null: not asked).
    before_drench: bool | None = None
    no_sample_reason: str | None = None
    outcome_note: str | None = None
    # A scan still waiting for its result: a gestation day under this one needs
    # 'Is it right?' answered (null: no such day is known).
    confirm_below_day: int | None = None
    recorded_at: datetime
    voided_at: datetime | None = None
    results: list[LabResultOut] = Field(default_factory=list)
    can_void: bool = False


class SampleAskOut(BaseModel):
    """One sample the duty still asks for (``animal_id`` null: the pooled
    dung sample, from ``pool_size`` of ``pool_candidates``)."""

    animal_id: int | None = None
    tag: str = ""
    kind: str
    tests: list[str] = Field(default_factory=list)
    # One of these is needed, beside the tests when there are any (repair 6: an
    # iELISA or CFT on the second blood of a swollen testicle).
    choices: list[str] = Field(default_factory=list)
    optional: list[str] = Field(default_factory=list)
    pool_candidates: list[int] = Field(default_factory=list)
    # The candidates' ear tags, aligned with pool_candidates.
    pool_tags: list[str] = Field(default_factory=list)
    pool_size: int = 0
    # Repair 1 (IR5): the first day a sample counts (a worm count 14 days
    # after her drench, a second serology 30 days after the first, a re-scan
    # 14 days after a not-sure scan, the day-30 visit's day), and the pooled
    # baseline's last (the day before the first drench of any of its goats).
    not_before: date | None = None
    not_after: date | None = None
    # Repair 5 (IR35): she was there on the day asked about and left since: her
    # row may be entered and is never waited for. ``pool_left``: the pool's
    # goats that left.
    left: bool = False
    pool_left: list[int] = Field(default_factory=list)
    # A pool's drench day: dung taken from that day on says whether it was
    # taken before the drench.
    drench_on: date | None = None
    # A scan: a gestation day under this one needs 'Is it right?' answered.
    confirm_below_day: int | None = None


class ConfirmGestationOut(BaseModel):
    """A scan saved with a gestation day much earlier than her record, the
    arrival check or another scan, not confirmed: it dates nothing until it is
    (void the result and enter it again, confirmed, or correct her record)."""

    animal_id: int
    animal_tag: str
    result_id: int
    gestation_day: int
    confirm_below_day: int


class LateSampleDutyOut(BaseModel):
    """A sample duty the app closed because its goat died or left: a sample
    taken by ``until`` may still be entered on it (IR35)."""

    task_id: int
    title_key: str | None = None
    title: str
    title_args: dict[str, object] = Field(default_factory=dict)
    due_date: date
    until: date


class LabResultsPageOut(BaseModel):
    """GET /api/health/test-results?task_id=: what a sample duty asks, and
    what was recorded through it (``on``: for a sample taken that day); or
    ?animal_id=: every live sample of one goat (with results); or
    ?waiting=true: every sample of the farm still waiting for a result, and
    the duties closed lately because their goat left (``late_duties``)."""

    task_id: int | None = None
    task_status: str | None = None
    title_key: str | None = None
    purchase_batch_id: int | None = None
    asks: list[SampleAskOut] = Field(default_factory=list)
    open_asks: list[SampleAskOut] = Field(default_factory=list)
    # The day the asks are for, the goats of the duty not due yet (each with
    # her first day), and the first day any goat can be sampled.
    on: date | None = None
    not_due: list[SampleAskOut] = Field(default_factory=list)
    first_day: date | None = None
    # A voided day-30 answer to put right: that visit's own day.
    visit_on: date | None = None
    # The app closed this duty because its goats left: a sample taken by this
    # day may still be entered.
    late_until: date | None = None
    needs_sexes_apart: bool = False
    samples: list[LabSampleOut] = Field(default_factory=list)
    late_duties: list[LateSampleDutyOut] = Field(default_factory=list)


class SamplesOut(BaseModel):
    task_id: int
    task_status: str
    samples: list[LabSampleOut]
    notes: dict[str, str] = Field(default_factory=dict)
    created_task_ids: list[int] = Field(default_factory=list)
    confirm_gestation: list[ConfirmGestationOut] = Field(default_factory=list)


class ResultsOut(BaseModel):
    sample: LabSampleOut
    created_task_ids: list[int] = Field(default_factory=list)
    confirm_gestation: list[ConfirmGestationOut] = Field(default_factory=list)


class ResultVoidOut(BaseModel):
    result: LabResultOut
    skipped_task_ids: list[int] = Field(default_factory=list)


__all__ = [
    "ConfirmGestationOut",
    "GoatScoreIn",
    "LabResultIn",
    "LabResultOut",
    "LabResultsPageOut",
    "LabSampleOut",
    "LateSampleDutyOut",
    "ResultVoidOut",
    "ResultsIn",
    "ResultsOut",
    "SampleAskOut",
    "SampleRowIn",
    "SamplesIn",
    "SamplesOut",
    "VoidIn",
]
