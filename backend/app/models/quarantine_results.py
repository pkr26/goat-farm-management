"""Test samples and results, quarantine inspections and findings, breeding bars
and brucellosis investigations (quarantine-v2 round B, migration f9b1d3e5a7c2).

The owner's research register of 18 December 2026 (H08-QUARANTINE, Q14, Q18)
as amended by the decided owner decisions of 22 December 2026 (OD-9: per-goat
worm counts; OD-19: the Johne's screen; OD-21: no lime on abortion remains).

* ``animal_test_samples``: one sample taken from one goat (a pooled dung
  sample names its goats instead), the tests asked of it, or a 'no sample
  today' row. ``animal_test_results``: one test's result on a sample (one
  live result per sample and test); a correction voids the result and enters
  a new one on the same sample, so no new blood draw is needed.
* ``quarantine_inspections`` (ARRIVAL, the day-1 check; VET_VISIT, the day-30
  visit) with their per-goat rows ``quarantine_goat_checks``;
  ``quarantine_findings``: what the arrival check found on a goat (orf, an
  abscess, lameness, foot rot, itchy crusted skin, ticks, lice, pallor, a
  swollen testicle), cleared by the vet with a reference.
* ``animal_breeding_bars``: a durable bar (brucellosis or Johne's positive, a
  Johne's reactor, a CCPP carrier, eggs after the re-drench, a meat-only
  litter) that refuses a service, a joining and a BREEDING move and keeps the
  goat on the cull list; a conception never clears it (R72). The
  slaughter-only reasons also refuse a live sale (R40, R45).
* ``brucellosis_investigations``: one open investigation per goat (an RBPT
  reactor, a swollen testicle; abortions and stillbirths from round E).

Every table is append-only in the database (the migration's triggers): a row
is voided once, a finding cleared once and an investigation closed once;
nothing is ever edited or deleted. Every reader filters voided rows.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from ..utils import utcnow
from .medicine_reference import json_array_literal


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


# ---------------------------------------------------------------------------
# Vocabularies (the migration freezes literal copies; tests tie them).
# ---------------------------------------------------------------------------
FEC_POOLED = "FEC_POOLED"
FEC = "FEC"
SERUM = "SERUM"
JOHNES_FAECES = "JOHNES_FAECES"
BLOOD_SMEAR = "BLOOD_SMEAR"
SKIN_SCRAPING = "SKIN_SCRAPING"
PREGNANCY_SCAN = "PREGNANCY_SCAN"
SAMPLE_KINDS: tuple[str, ...] = (
    FEC_POOLED,
    FEC,
    SERUM,
    JOHNES_FAECES,
    BLOOD_SMEAR,
    SKIN_SCRAPING,
    PREGNANCY_SCAN,
)
# The kinds a pool may hold: the day-1 pooled dung sample (up to 10 goats,
# every goat when fewer) and the owner's priced Johne's pools of up to 5
# (OD-19 part 2).
POOLED_KINDS: tuple[str, ...] = (FEC_POOLED, JOHNES_FAECES)
FEC_POOL_MAX = 10
JOHNES_POOL_MAX = 5

TEST_FEC = "FEC"
TEST_RBPT = "RBPT"
TEST_IELISA = "IELISA"
TEST_CFT = "CFT"
TEST_JOHNES_PCR = "JOHNES_PCR"
TEST_JOHNES_ELISA = "JOHNES_ELISA"
TEST_BLOOD_SMEAR = "BLOOD_SMEAR"
TEST_SKIN_SCRAPING = "SKIN_SCRAPING"
TEST_PREGNANCY_SCAN = "PREGNANCY_SCAN"
TEST_CODES: tuple[str, ...] = (
    TEST_FEC,
    TEST_RBPT,
    TEST_IELISA,
    TEST_CFT,
    TEST_JOHNES_PCR,
    TEST_JOHNES_ELISA,
    TEST_BLOOD_SMEAR,
    TEST_SKIN_SCRAPING,
    TEST_PREGNANCY_SCAN,
)
# The tests each kind of sample can carry.
TESTS_BY_KIND: dict[str, tuple[str, ...]] = {
    FEC_POOLED: (TEST_FEC,),
    FEC: (TEST_FEC,),
    SERUM: (TEST_RBPT, TEST_IELISA, TEST_CFT, TEST_JOHNES_ELISA),
    JOHNES_FAECES: (TEST_JOHNES_PCR,),
    BLOOD_SMEAR: (TEST_BLOOD_SMEAR,),
    SKIN_SCRAPING: (TEST_SKIN_SCRAPING,),
    PREGNANCY_SCAN: (TEST_PREGNANCY_SCAN,),
}
CONFIRMATION_TESTS: tuple[str, ...] = (TEST_IELISA, TEST_CFT)
# A Johne's test on a sample kept frozen (no lab yet) holds no release
# (OD-19 part 9: 'the release does not wait').
FROZEN_WAIT_TESTS: tuple[str, ...] = (TEST_JOHNES_PCR, TEST_JOHNES_ELISA)

POSITIVE = "POSITIVE"
NEGATIVE = "NEGATIVE"
INCONCLUSIVE = "INCONCLUSIVE"
SAMPLE_FAILED = "SAMPLE_FAILED"
PREGNANT = "PREGNANT"
OPEN = "OPEN"
NOT_SURE = "NOT_SURE"
LAB_RESULTS: tuple[str, ...] = (POSITIVE, NEGATIVE, INCONCLUSIVE, SAMPLE_FAILED)
# A worm count is positive (strongyle-type eggs found) or negative, or the
# sample was spoiled; it is never 'inconclusive' (R17).
FEC_RESULTS: tuple[str, ...] = (POSITIVE, NEGATIVE, SAMPLE_FAILED)
SCAN_RESULTS: tuple[str, ...] = (PREGNANT, OPEN, NOT_SURE)
RESULT_VALUES: tuple[str, ...] = (*LAB_RESULTS, *SCAN_RESULTS)
# R17: a count with no method is refused; the detection limit is one egg
# times the method's multiplication factor.
FEC_METHODS: tuple[str, ...] = ("MCMASTER", "MINI_FLOTAC", "FLOTAC", "WISCONSIN")
FEC_MAX_FACTOR = 100
FEC_MAX_EPG = 1_000_000
SCAN_ROUTES: tuple[str, ...] = ("TRANSRECTAL", "TRANSABDOMINAL")
# R61, DAHD SVTG 4.2 (repair 1): the organism a positive blood smear shows;
# the tick-fever treatment's evidence matches it (Anaplasma: oxytetracycline
# or imidocarb; Babesia: diminazene or imidocarb; Theileria: buparvaquone).
SMEAR_ORGANISMS: tuple[str, ...] = ("THEILERIA", "BABESIA", "ANAPLASMA", "OTHER")
SCAN_MAX_GESTATION_DAY = 160
SCAN_MAX_KIDS = 5

INSPECTION_ARRIVAL = "ARRIVAL"
INSPECTION_VET_VISIT = "VET_VISIT"
INSPECTION_KINDS: tuple[str, ...] = (INSPECTION_ARRIVAL, INSPECTION_VET_VISIT)
# The arrival check's signs that, with a fever, may be a scheduled disease
# (R46: cough, fast breathing, nose or eye discharge, mouth sores,
# diarrhoea, pox-like lesions, blisters or raw skin at the feet).
HOLD_SIGNS: tuple[str, ...] = (
    "COUGH",
    "FAST_BREATHING",
    "NASAL_DISCHARGE",
    "EYE_DISCHARGE",
    "MOUTH_SORES",
    "DIARRHOEA",
    "POX_LESIONS",
    "FOOT_BLISTERS",
)
FEVER_C = Decimal("40.0")
# R61, pa-02 (6) ('a blood smear for any pale or feverish arrival'), repair 3:
# FAMACHA 4 (pale pink) and 5 (white) are the card's anaemic scores (the
# register's fitness band, FAMACHA 4-5), so an arrival scored 4 or more is
# pale for the smear whether or not the pale-eyelids box is ticked.
PALE_FAMACHA_MIN = 4

FINDING_KINDS: tuple[str, ...] = (
    "ORF",
    "ABSCESS",
    "LAMENESS",
    "FOOT_ROT",
    "ITCHY_CRUSTED",
    "TICKS",
    "LICE",
    "PALE",
    "ORCHITIS",
    "LATE_PREGNANT",
)
# Repair 5 (Q14, design 5): the vet's look 'visibly late in pregnancy' of the
# arrival check, kept as a finding so the vet may answer 'she is not late' with
# a reference (the clear-finding route). Written by the server from the check's
# own box, never typed as a finding, and it never holds a release.
LATE_PREGNANT_FINDING = "LATE_PREGNANT"
# R62, R59: the findings the vet clears, with a reference, before the goat
# may leave (FINDING_OPEN; round C's release rule reads them per goat). R43
# read strictly (repair 1): a swollen testicle also needs the vet's
# referenced clearance of the lesion, whatever the serology.
FINDINGS_NEEDING_CLEARANCE: tuple[str, ...] = (
    "ORF",
    "ABSCESS",
    "LAMENESS",
    "FOOT_ROT",
    "ITCHY_CRUSTED",
    "ORCHITIS",
)
CLEARANCE_KINDS: tuple[str, ...] = ("VET_NOTE", "LAB_RESULT", "AHD_NOTE")

BAR_BRUCELLOSIS_POSITIVE = "BRUCELLOSIS_POSITIVE"
BAR_JOHNES_POSITIVE = "JOHNES_POSITIVE"
BAR_JOHNES_REACTOR = "JOHNES_REACTOR"
BAR_CCPP_CARRIER = "CCPP_CARRIER"
BAR_EGGS_AFTER_REDRENCH = "EGGS_AFTER_REDRENCH"
BAR_MEAT_ONLY_LITTER = "MEAT_ONLY_LITTER"
BAR_REASONS: tuple[str, ...] = (
    BAR_BRUCELLOSIS_POSITIVE,
    BAR_JOHNES_POSITIVE,
    BAR_JOHNES_REACTOR,
    BAR_CCPP_CARRIER,
    BAR_EGGS_AFTER_REDRENCH,
    BAR_MEAT_ONLY_LITTER,
)
# Never released or sold live: CULLED to a licensed slaughterhouse (or as the
# DVO directs) or DEAD (put down) only (R40 (3), R45 (1)-(2)).
SLAUGHTER_ONLY_BARS: tuple[str, ...] = (
    BAR_BRUCELLOSIS_POSITIVE,
    BAR_JOHNES_POSITIVE,
    BAR_JOHNES_REACTOR,
    BAR_CCPP_CARRIER,
)
# Never released to the herd pens (round B holds the whole batch release
# while one is in quarantine; round C releases per goat).
RELEASE_FORBIDDING_BARS: tuple[str, ...] = (*SLAUGHTER_ONLY_BARS, BAR_EGGS_AFTER_REDRENCH)
# Never bred, and sold for meat only, in any pen while slaughter is lawful.
MEAT_ONLY_BARS: tuple[str, ...] = (BAR_EGGS_AFTER_REDRENCH, BAR_MEAT_ONLY_LITTER)

INVESTIGATION_KINDS: tuple[str, ...] = (
    "ABORTION",
    "ABORTION_OBSERVED",
    "STILLBIRTH",
    "ORCHITIS",
    "RBPT_REACTOR",
)
INVESTIGATION_OPEN = "OPEN"
INVESTIGATION_STATUSES: tuple[str, ...] = (INVESTIGATION_OPEN, "NEGATIVE", "POSITIVE", "LEFT_HERD")

VOID_REASON_LENGTH = 255
REFERENCE_LENGTH = 255
NOTE_LENGTH = 500

_VOID_STATE = (
    "(voided_at IS NULL AND voided_by_id IS NULL AND void_reason IS NULL) OR "
    "(voided_at IS NOT NULL AND void_reason IS NOT NULL AND btrim(void_reason) <> '')"
)


class AnimalTestSample(Base):
    """One sample (or a pool, or 'no sample today') for the tests it names."""

    __tablename__ = "animal_test_samples"
    __table_args__ = (
        UniqueConstraint("farm_id", "id", name="uq_animal_test_samples_farm_id_id"),
        ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_animal_test_samples_animal",
        ),
        ForeignKeyConstraint(
            ["farm_id", "purchase_batch_id"],
            ["purchase_batches.farm_id", "purchase_batches.id"],
            name="fk_animal_test_samples_batch",
        ),
        # The terminal-duty purge nulls task_id through the single-column key;
        # the tenant key is checked at commit (models/tick_checks).
        ForeignKeyConstraint(
            ["farm_id", "task_id"],
            ["tasks.farm_id", "tasks.id"],
            name="fk_animal_test_samples_task",
            deferrable=True,
            initially="DEFERRED",
        ),
        CheckConstraint(f"kind IN ({_in(SAMPLE_KINDS)})", name="ck_animal_test_samples_kind"),
        CheckConstraint(
            "jsonb_typeof(pool_animal_ids) = 'array' AND "
            "((animal_id IS NOT NULL AND jsonb_array_length(pool_animal_ids) = 0) OR "
            "(animal_id IS NULL AND purchase_batch_id IS NOT NULL AND ("
            f"(kind = '{FEC_POOLED}' AND jsonb_array_length(pool_animal_ids) BETWEEN 1 AND "
            f"{FEC_POOL_MAX}) OR "
            f"(kind = '{JOHNES_FAECES}' AND jsonb_array_length(pool_animal_ids) BETWEEN 2 AND "
            f"{JOHNES_POOL_MAX}))))",
            name="ck_animal_test_samples_target",
        ),
        CheckConstraint(
            "jsonb_typeof(tests_requested) = 'array' AND "
            f"tests_requested <@ '{json_array_literal(TEST_CODES)}'::jsonb AND "
            "(jsonb_array_length(tests_requested) > 0 OR no_sample_reason IS NOT NULL)",
            name="ck_animal_test_samples_tests",
        ),
        CheckConstraint(
            "no_sample_reason IS NULL OR btrim(no_sample_reason) <> ''",
            name="ck_animal_test_samples_no_sample_reason",
        ),
        CheckConstraint(
            f"before_drench IS NULL OR (kind = '{FEC_POOLED}' AND no_sample_reason IS NULL)",
            name="ck_animal_test_samples_before_drench",
        ),
        CheckConstraint(
            "pot_number IS NULL OR btrim(pot_number) <> ''",
            name="ck_animal_test_samples_pot_number",
        ),
        CheckConstraint(
            f"NOT stored_frozen OR kind IN ('{JOHNES_FAECES}', '{SERUM}')",
            name="ck_animal_test_samples_frozen",
        ),
        CheckConstraint(_VOID_STATE, name="ck_animal_test_samples_void_state"),
        Index("ix_animal_test_samples_farm_animal_day", "farm_id", "animal_id", "sampled_on", "id"),
        Index("ix_animal_test_samples_farm_batch", "farm_id", "purchase_batch_id"),
        Index("ix_animal_test_samples_farm_task", "farm_id", "task_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    # NULL for a pool (pool_animal_ids names its goats, all of one batch).
    animal_id: Mapped[int | None] = mapped_column(Integer)
    purchase_batch_id: Mapped[int | None] = mapped_column(Integer)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(16))
    sampled_on: Mapped[date] = mapped_column(Date)
    pot_number: Mapped[str | None] = mapped_column(String(40))
    pool_animal_ids: Mapped[list[int]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    tests_requested: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # OD-19 part 9: kept frozen until a lab is found; the release does not wait.
    stored_frozen: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # R4 (repair 5): a pooled dung sample taken on the drench day itself: the
    # crew says whether it was taken before the drench (NULL: taken on another
    # day, not asked). Only one taken before any drench is a baseline.
    before_drench: Mapped[bool | None] = mapped_column(Boolean)
    # 'No sample today': why (the step books a catch-up or re-sample).
    no_sample_reason: Mapped[str | None] = mapped_column(String(NOTE_LENGTH))
    # A row that conflicts with the goat's records is saved with this note.
    outcome_note: Mapped[str | None] = mapped_column(String(NOTE_LENGTH))
    recorded_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    recorded_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    voided_at: Mapped[datetime | None]
    voided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    void_reason: Mapped[str | None] = mapped_column(String(VOID_REASON_LENGTH))


class AnimalTestResult(Base):
    """One test's result on a sample (one live result per sample and test)."""

    __tablename__ = "animal_test_results"
    __table_args__ = (
        UniqueConstraint("farm_id", "id", name="uq_animal_test_results_farm_id_id"),
        ForeignKeyConstraint(
            ["farm_id", "sample_id"],
            ["animal_test_samples.farm_id", "animal_test_samples.id"],
            name="fk_animal_test_results_sample",
        ),
        ForeignKeyConstraint(
            ["farm_id", "breeding_record_id"],
            ["breeding_records.farm_id", "breeding_records.id"],
            name="fk_animal_test_results_breeding_record",
        ),
        CheckConstraint(
            f"(breeding_record_id IS NULL AND NOT gestation_confirmed) OR result = '{PREGNANT}'",
            name="ck_animal_test_results_pregnancy_link",
        ),
        CheckConstraint(f"test IN ({_in(TEST_CODES)})", name="ck_animal_test_results_test"),
        CheckConstraint(
            f"(test = '{TEST_PREGNANCY_SCAN}' AND result IN ({_in(SCAN_RESULTS)})) OR "
            f"(test = '{TEST_FEC}' AND result IN ({_in(FEC_RESULTS)})) OR "
            f"(test NOT IN ('{TEST_PREGNANCY_SCAN}', '{TEST_FEC}') AND "
            f"result IN ({_in(LAB_RESULTS)}))",
            name="ck_animal_test_results_result",
        ),
        CheckConstraint(
            f"test <> '{TEST_FEC}' OR result = '{SAMPLE_FAILED}' OR "
            f"(fec_method IN ({_in(FEC_METHODS)}) AND multiplication_factor BETWEEN 1 AND "
            f"{FEC_MAX_FACTOR} AND eggs_counted >= 0 AND strongyle_epg >= 0 AND "
            f"strongyle_epg <= {FEC_MAX_EPG} AND (strongyle_epg > 0) = (result = '{POSITIVE}'))",
            name="ck_animal_test_results_fec",
        ),
        CheckConstraint(
            f"test = '{TEST_FEC}' OR (fec_method IS NULL AND multiplication_factor IS NULL AND "
            "eggs_counted IS NULL AND strongyle_epg IS NULL AND nematodirus_epg IS NULL AND "
            "trichuris_epg IS NULL AND moniezia_epg IS NULL AND amphistome_epg IS NULL AND "
            "fasciola_epg IS NULL AND opg IS NULL AND NOT sedimentation_done)",
            name="ck_animal_test_results_fec_fields",
        ),
        CheckConstraint(
            f"(nematodirus_epg IS NULL OR nematodirus_epg BETWEEN 0 AND {FEC_MAX_EPG}) AND "
            f"(trichuris_epg IS NULL OR trichuris_epg BETWEEN 0 AND {FEC_MAX_EPG}) AND "
            f"(moniezia_epg IS NULL OR moniezia_epg BETWEEN 0 AND {FEC_MAX_EPG}) AND "
            f"(amphistome_epg IS NULL OR amphistome_epg BETWEEN 0 AND {FEC_MAX_EPG}) AND "
            f"(fasciola_epg IS NULL OR fasciola_epg BETWEEN 0 AND {FEC_MAX_EPG}) AND "
            f"(opg IS NULL OR opg BETWEEN 0 AND {FEC_MAX_EPG}) AND "
            "((amphistome_epg IS NULL AND fasciola_epg IS NULL) OR sedimentation_done)",
            name="ck_animal_test_results_egg_counts",
        ),
        CheckConstraint(
            f"(test = '{TEST_PREGNANCY_SCAN}' AND result <> '{NOT_SURE}' AND scan_route IN "
            f"({_in(SCAN_ROUTES)})) OR (test = '{TEST_PREGNANCY_SCAN}' AND result = '{NOT_SURE}' "
            f"AND (scan_route IS NULL OR scan_route IN ({_in(SCAN_ROUTES)}))) OR "
            f"(test <> '{TEST_PREGNANCY_SCAN}' AND scan_route IS NULL)",
            name="ck_animal_test_results_scan_route",
        ),
        CheckConstraint(
            f"(result = '{PREGNANT}' AND gestation_day BETWEEN 1 AND {SCAN_MAX_GESTATION_DAY} "
            f"AND (kid_count IS NULL OR kid_count BETWEEN 1 AND {SCAN_MAX_KIDS})) OR "
            f"(result <> '{PREGNANT}' AND gestation_day IS NULL AND kid_count IS NULL)",
            name="ck_animal_test_results_scan_fields",
        ),
        CheckConstraint(
            "lab_reference IS NULL OR btrim(lab_reference) <> ''",
            name="ck_animal_test_results_lab_reference",
        ),
        CheckConstraint(
            f"smear_organism IS NULL OR (test = '{TEST_BLOOD_SMEAR}' AND result = '{POSITIVE}' "
            f"AND smear_organism IN ({_in(SMEAR_ORGANISMS)}))",
            name="ck_animal_test_results_smear_organism",
        ),
        CheckConstraint(_VOID_STATE, name="ck_animal_test_results_void_state"),
        Index(
            "uq_animal_test_results_live",
            "farm_id",
            "sample_id",
            "test",
            unique=True,
            postgresql_where=text("voided_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    sample_id: Mapped[int] = mapped_column(Integer)
    test: Mapped[str] = mapped_column(String(16))
    result: Mapped[str] = mapped_column(String(16))
    resulted_on: Mapped[date] = mapped_column(Date)
    # R17: the worm count (strongyle-type eggs drive the re-drench).
    fec_method: Mapped[str | None] = mapped_column(String(16))
    multiplication_factor: Mapped[int | None] = mapped_column(SmallInteger)
    eggs_counted: Mapped[int | None] = mapped_column(Integer)
    strongyle_epg: Mapped[int | None] = mapped_column(Integer)
    nematodirus_epg: Mapped[int | None] = mapped_column(Integer)
    trichuris_epg: Mapped[int | None] = mapped_column(Integer)
    moniezia_epg: Mapped[int | None] = mapped_column(Integer)
    amphistome_epg: Mapped[int | None] = mapped_column(Integer)
    fasciola_epg: Mapped[int | None] = mapped_column(Integer)
    opg: Mapped[int | None] = mapped_column(Integer)
    sedimentation_done: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # A pregnancy scan (R19 (2), R20).
    scan_route: Mapped[str | None] = mapped_column(String(16))
    gestation_day: Mapped[int | None] = mapped_column(SmallInteger)
    kid_count: Mapped[int | None] = mapped_column(SmallInteger)
    # Repair 5: a scan that puts her more than the scan error EARLIER than her
    # record, the arrival look or another scan dates her only once somebody
    # answered 'yes, that is right' to it (IR40).
    gestation_confirmed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # The pregnancy this scan recorded or re-dated: written once, after the
    # result (services/quarantine_pregnancy); a void of the scan gives the
    # record back what a person had said, or closes it (IR37).
    breeding_record_id: Mapped[int | None] = mapped_column(Integer)
    # A positive blood smear's organism (R61; None: not named).
    smear_organism: Mapped[str | None] = mapped_column(String(12))
    lab_reference: Mapped[str | None] = mapped_column(String(REFERENCE_LENGTH))
    note: Mapped[str | None] = mapped_column(String(NOTE_LENGTH))
    recorded_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    recorded_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    voided_at: Mapped[datetime | None]
    voided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    void_reason: Mapped[str | None] = mapped_column(String(VOID_REASON_LENGTH))


class QuarantineInspection(Base):
    """A batch's day-1 arrival check or day-30 vet visit (its batch facts)."""

    __tablename__ = "quarantine_inspections"
    __table_args__ = (
        UniqueConstraint("farm_id", "id", name="uq_quarantine_inspections_farm_id_id"),
        ForeignKeyConstraint(
            ["farm_id", "purchase_batch_id"],
            ["purchase_batches.farm_id", "purchase_batches.id"],
            name="fk_quarantine_inspections_batch",
        ),
        ForeignKeyConstraint(
            ["farm_id", "task_id"],
            ["tasks.farm_id", "tasks.id"],
            name="fk_quarantine_inspections_task",
            deferrable=True,
            initially="DEFERRED",
        ),
        CheckConstraint(
            f"kind IN ({_in(INSPECTION_KINDS)})", name="ck_quarantine_inspections_kind"
        ),
        CheckConstraint(
            f"kind = '{INSPECTION_ARRIVAL}' OR footbath_done IS NULL",
            name="ck_quarantine_inspections_footbath",
        ),
        CheckConstraint(_VOID_STATE, name="ck_quarantine_inspections_void_state"),
        Index(
            "uq_quarantine_inspections_live_arrival",
            "farm_id",
            "purchase_batch_id",
            unique=True,
            postgresql_where=text(f"kind = '{INSPECTION_ARRIVAL}' AND voided_at IS NULL"),
        ),
        Index("ix_quarantine_inspections_farm_batch", "farm_id", "purchase_batch_id", "kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    purchase_batch_id: Mapped[int] = mapped_column(Integer)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(12))
    inspected_on: Mapped[date] = mapped_column(Date)
    # R3: the 10% zinc sulphate footbath after the goats drank and rested.
    footbath_done: Mapped[bool | None] = mapped_column(Boolean)
    # R2 (11), R19 (5): intact males 4 months+ kept apart from females 3 months+.
    sexes_apart: Mapped[bool] = mapped_column(Boolean)
    note: Mapped[str | None] = mapped_column(String(NOTE_LENGTH))
    recorded_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    recorded_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    voided_at: Mapped[datetime | None]
    voided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    void_reason: Mapped[str | None] = mapped_column(String(VOID_REASON_LENGTH))


class QuarantineGoatCheck(Base):
    """One goat's row of an inspection (voided with its inspection)."""

    __tablename__ = "quarantine_goat_checks"
    __table_args__ = (
        UniqueConstraint("farm_id", "id", name="uq_quarantine_goat_checks_farm_id_id"),
        UniqueConstraint(
            "farm_id", "inspection_id", "animal_id", name="uq_quarantine_goat_checks_goat"
        ),
        ForeignKeyConstraint(
            ["farm_id", "inspection_id"],
            ["quarantine_inspections.farm_id", "quarantine_inspections.id"],
            name="fk_quarantine_goat_checks_inspection",
        ),
        ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_quarantine_goat_checks_animal",
        ),
        CheckConstraint(
            "(temperature_c IS NULL OR (temperature_c >= 30.0 AND temperature_c <= 45.0)) AND "
            "(recheck_temperature_c IS NULL OR (recheck_temperature_c >= 30.0 AND "
            "recheck_temperature_c <= 45.0))",
            name="ck_quarantine_goat_checks_temperature",
        ),
        CheckConstraint(
            "famacha IS NULL OR famacha BETWEEN 1 AND 5", name="ck_quarantine_goat_checks_famacha"
        ),
        CheckConstraint(
            "weight_kg IS NULL OR (weight_kg > 0 AND weight_kg <= 1000)",
            name="ck_quarantine_goat_checks_weight",
        ),
        CheckConstraint(
            "bcs IS NULL OR (bcs >= 1.0 AND bcs <= 5.0)", name="ck_quarantine_goat_checks_bcs"
        ),
        CheckConstraint(
            "nursing_count IS NULL OR nursing_count BETWEEN 0 AND 5",
            name="ck_quarantine_goat_checks_nursing",
        ),
        CheckConstraint(
            "age_months IS NULL OR (age_months > 0 AND age_months <= 240)",
            name="ck_quarantine_goat_checks_age",
        ),
        CheckConstraint(
            "jsonb_typeof(hold_signs) = 'array' AND "
            f"hold_signs <@ '{json_array_literal(HOLD_SIGNS)}'::jsonb",
            name="ck_quarantine_goat_checks_hold_signs",
        ),
        Index("ix_quarantine_goat_checks_farm_animal", "farm_id", "animal_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    inspection_id: Mapped[int] = mapped_column(Integer)
    animal_id: Mapped[int] = mapped_column(Integer)
    temperature_c: Mapped[Decimal | None] = mapped_column(Numeric(3, 1))
    # A hot goat breathing fast with no other sign is re-taken once cool (R2 (1)).
    recheck_temperature_c: Mapped[Decimal | None] = mapped_column(Numeric(3, 1))
    famacha: Mapped[int | None] = mapped_column(SmallInteger)
    bcs: Mapped[Decimal | None] = mapped_column(Numeric(2, 1))
    # The weight taken (also written as the goat's WeightRecord of the day).
    weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    # Repair 1 (IR11): re-weighed and confirmed (a weight 3x or a third of her
    # reference weight is kept only so).
    weight_confirmed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # Her own age estimate (teeth and size, R28), and her estimated birth date
    # before and after it.
    age_months: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    estimated_dob_before: Mapped[date | None] = mapped_column(Date)
    estimated_dob_after: Mapped[date | None] = mapped_column(Date)
    # Her own-age stamp before the check (a void gives it back, repair 5).
    own_age_recorded_before: Mapped[date | None] = mapped_column(Date)
    nursing_count: Mapped[int | None] = mapped_column(SmallInteger)
    visibly_late_pregnant: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    hold_signs: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    note: Mapped[str | None] = mapped_column(String(NOTE_LENGTH))


class QuarantineFinding(Base):
    """What the arrival check found on a goat; the vet clears it once."""

    __tablename__ = "quarantine_findings"
    __table_args__ = (
        UniqueConstraint("farm_id", "id", name="uq_quarantine_findings_farm_id_id"),
        ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_quarantine_findings_animal",
        ),
        ForeignKeyConstraint(
            ["farm_id", "purchase_batch_id"],
            ["purchase_batches.farm_id", "purchase_batches.id"],
            name="fk_quarantine_findings_batch",
        ),
        ForeignKeyConstraint(
            ["farm_id", "inspection_id"],
            ["quarantine_inspections.farm_id", "quarantine_inspections.id"],
            name="fk_quarantine_findings_inspection",
        ),
        CheckConstraint(f"kind IN ({_in(FINDING_KINDS)})", name="ck_quarantine_findings_kind"),
        CheckConstraint(
            "(cleared_on IS NULL AND cleared_by_id IS NULL AND clearance_kind IS NULL AND "
            "clearance_reference IS NULL AND vet_name IS NULL) OR "
            f"(cleared_on IS NOT NULL AND clearance_kind IN ({_in(CLEARANCE_KINDS)}) AND "
            "clearance_reference IS NOT NULL AND btrim(clearance_reference) <> '' AND "
            "vet_name IS NOT NULL AND btrim(vet_name) <> '' AND cleared_on >= found_on)",
            name="ck_quarantine_findings_clearance",
        ),
        CheckConstraint(_VOID_STATE, name="ck_quarantine_findings_void_state"),
        Index("ix_quarantine_findings_farm_animal", "farm_id", "animal_id"),
        Index("ix_quarantine_findings_farm_batch", "farm_id", "purchase_batch_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    animal_id: Mapped[int] = mapped_column(Integer)
    purchase_batch_id: Mapped[int | None] = mapped_column(Integer)
    inspection_id: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    found_on: Mapped[date] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(NOTE_LENGTH))
    recorded_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    recorded_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    cleared_on: Mapped[date | None] = mapped_column(Date)
    cleared_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    clearance_kind: Mapped[str | None] = mapped_column(String(12))
    clearance_reference: Mapped[str | None] = mapped_column(String(REFERENCE_LENGTH))
    vet_name: Mapped[str | None] = mapped_column(String(120))
    voided_at: Mapped[datetime | None]
    voided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    void_reason: Mapped[str | None] = mapped_column(String(VOID_REASON_LENGTH))


class AnimalBreedingBar(Base):
    """A durable breeding bar (R72): never cleared by a conception."""

    __tablename__ = "animal_breeding_bars"
    __table_args__ = (
        UniqueConstraint("farm_id", "id", name="uq_animal_breeding_bars_farm_id_id"),
        ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_animal_breeding_bars_animal",
        ),
        ForeignKeyConstraint(
            ["farm_id", "source_result_id"],
            ["animal_test_results.farm_id", "animal_test_results.id"],
            name="fk_animal_breeding_bars_result",
        ),
        ForeignKeyConstraint(
            ["farm_id", "source_animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_animal_breeding_bars_source_animal",
        ),
        CheckConstraint(f"reason IN ({_in(BAR_REASONS)})", name="ck_animal_breeding_bars_reason"),
        CheckConstraint(
            f"slaughter_only = (reason IN ({_in(SLAUGHTER_ONLY_BARS)}))",
            name="ck_animal_breeding_bars_slaughter_only",
        ),
        CheckConstraint(_VOID_STATE, name="ck_animal_breeding_bars_void_state"),
        Index(
            "uq_animal_breeding_bars_live",
            "farm_id",
            "animal_id",
            "reason",
            unique=True,
            postgresql_where=text("voided_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    animal_id: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(24))
    slaughter_only: Mapped[bool] = mapped_column(Boolean)
    placed_on: Mapped[date] = mapped_column(Date)
    # The result that set it (a void of that result voids the bar it alone set).
    source_result_id: Mapped[int | None] = mapped_column(Integer)
    # A meat-only litter's dam (the Johne's positive).
    source_animal_id: Mapped[int | None] = mapped_column(Integer)
    placed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    note: Mapped[str | None] = mapped_column(String(NOTE_LENGTH))
    recorded_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    voided_at: Mapped[datetime | None]
    voided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    void_reason: Mapped[str | None] = mapped_column(String(VOID_REASON_LENGTH))


class BrucellosisInvestigation(Base):
    """One goat's brucellosis investigation (R40, R43; R70-R76 in round E)."""

    __tablename__ = "brucellosis_investigations"
    __table_args__ = (
        UniqueConstraint("farm_id", "id", name="uq_brucellosis_investigations_farm_id_id"),
        ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_brucellosis_investigations_animal",
        ),
        ForeignKeyConstraint(
            ["farm_id", "purchase_batch_id"],
            ["purchase_batches.farm_id", "purchase_batches.id"],
            name="fk_brucellosis_investigations_batch",
        ),
        ForeignKeyConstraint(
            ["farm_id", "source_result_id"],
            ["animal_test_results.farm_id", "animal_test_results.id"],
            name="fk_brucellosis_investigations_result",
        ),
        ForeignKeyConstraint(
            ["farm_id", "source_finding_id"],
            ["quarantine_findings.farm_id", "quarantine_findings.id"],
            name="fk_brucellosis_investigations_finding",
        ),
        ForeignKeyConstraint(
            ["farm_id", "closed_by_result_id"],
            ["animal_test_results.farm_id", "animal_test_results.id"],
            name="fk_brucellosis_investigations_closing_result",
        ),
        CheckConstraint(
            f"kind IN ({_in(INVESTIGATION_KINDS)})", name="ck_brucellosis_investigations_kind"
        ),
        CheckConstraint(
            f"status IN ({_in(INVESTIGATION_STATUSES)}) AND "
            f"((status = '{INVESTIGATION_OPEN}') = (closed_on IS NULL)) AND "
            "(closed_on IS NULL OR closed_on >= started_on)",
            name="ck_brucellosis_investigations_status",
        ),
        CheckConstraint(_VOID_STATE, name="ck_brucellosis_investigations_void_state"),
        Index(
            "uq_brucellosis_investigations_open",
            "farm_id",
            "animal_id",
            unique=True,
            postgresql_where=text(f"status = '{INVESTIGATION_OPEN}' AND voided_at IS NULL"),
        ),
        Index("ix_brucellosis_investigations_farm_batch", "farm_id", "purchase_batch_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    animal_id: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))
    # Her purchase batch when it started in quarantine (round C: the cycle).
    purchase_batch_id: Mapped[int | None] = mapped_column(Integer)
    started_on: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12), default=INVESTIGATION_OPEN)
    closed_on: Mapped[date | None] = mapped_column(Date)
    source_result_id: Mapped[int | None] = mapped_column(Integer)
    source_finding_id: Mapped[int | None] = mapped_column(Integer)
    # The result that closed it (a void of that result reopens the chain).
    closed_by_result_id: Mapped[int | None] = mapped_column(Integer)
    started_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    recorded_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    voided_at: Mapped[datetime | None]
    voided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    void_reason: Mapped[str | None] = mapped_column(String(VOID_REASON_LENGTH))
