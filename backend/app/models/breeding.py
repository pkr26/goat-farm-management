"""Breeding & kidding."""

from __future__ import annotations

import datetime as dt
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base
from ..utils import utcnow
from .constants import PREGNANCY_LOSS_CAUSES
from .enums import (
    BreedingAuditAction,
    BreedingMethod,
    BreedingOutcome,
    DamVaccineStatus,
    KiddingEase,
    KidStatus,
    PregnancyConfirmedBy,
    ServiceOrigin,
    Sex,
    sql_in_values,
)

if TYPE_CHECKING:
    from .animals import Animal


class BreedingRecord(Base):
    __tablename__ = "breeding_records"
    # One open (PENDING) breeding per doe at the DB level: every record is
    # born PENDING, so this partial unique index serializes concurrent
    # double-submits that race past create_breeding_record's pre-check. A
    # CONFIRMED_PREGNANT row must NOT be covered here — record_kidding
    # resolves a pregnancy by adding the KiddingRecord row, not by changing
    # the outcome, so covering CONFIRMED would bar a doe from ever being
    # re-bred after her first kidding.
    __table_args__ = (
        UniqueConstraint("farm_id", "id", name="uq_breeding_records_farm_id_id"),
        CheckConstraint(
            f"loss_cause IS NULL OR loss_cause IN ({sql_in_values(PREGNANCY_LOSS_CAUSES)})",
            name="ck_breeding_loss_cause",
        ),
        CheckConstraint(
            "loss_date IS NULL OR loss_date >= breeding_date",
            name="ck_breeding_loss_after_breeding",
        ),
        CheckConstraint(
            "loss_date IS NULL OR ultrasound_result_date IS NULL "
            "OR loss_date >= ultrasound_result_date",
            name="ck_breeding_loss_after_ultrasound",
        ),
        # A direct operator-recorded loss must still fit the recording sanity
        # band (goat max gestation, models.species.GOAT_PROFILE); the tight
        # planning window stays enforced by the service layer.  ANIMAL_
        # STATUS_CHANGE is the internal administrative close emitted when a
        # doe leaves the herd after a stale pregnancy; it is deliberately
        # retained as a narrow exception so that herd retirement itself never
        # becomes impossible. A pregnancy recorded from an estimated service
        # date is anchored on its confirmation, like its kidding window
        # (breeding-fu-01, revision c5e7f9b1d3a6): its loss may fall up to the
        # confirmation + 200 days.
        CheckConstraint(
            "loss_date IS NULL OR loss_cause = 'ANIMAL_STATUS_CHANGE' "
            "OR loss_date <= breeding_date + 200 "
            "OR (service_date_estimated IS TRUE AND ultrasound_result_date IS NOT NULL "
            "AND loss_date <= ultrasound_result_date + 200)",
            name="ck_breeding_loss_within_max_gestation",
        ),
        CheckConstraint(
            "(outcome = 'ABORTED' AND pregnant IS FALSE "
            "AND loss_date IS NOT NULL AND loss_cause IS NOT NULL "
            "AND loss_recorded_at IS NOT NULL) OR "
            "(outcome <> 'ABORTED' AND loss_date IS NULL AND loss_cause IS NULL "
            "AND loss_notes IS NULL AND loss_recorded_by_id IS NULL "
            "AND loss_recorded_at IS NULL)",
            name="ck_breeding_loss_metadata_matches_outcome",
        ),
        CheckConstraint(
            f"method IN ({sql_in_values(BreedingMethod)})",
            name="ck_breeding_records_method",
        ),
        CheckConstraint(
            f"service_origin IN ({sql_in_values(ServiceOrigin)})",
            name="ck_breeding_records_service_origin",
        ),
        # A herd service names a herd sire (NATURAL); AI services may name the
        # semen bull instead (or neither, when the straw identity was not
        # recorded). An off-farm (EXTERNAL) service is NATURAL cover by the
        # seller's or a neighbour's buck: no herd buck, no semen buck, and only
        # it may carry the off-farm sire note and breed (breeding-01).
        CheckConstraint(
            "(service_origin = 'EXTERNAL' AND method = 'NATURAL' AND buck_id IS NULL "
            "AND semen_sire_name IS NULL) OR "
            "(service_origin = 'HERD' AND external_sire_note IS NULL "
            "AND external_sire_breed IS NULL "
            "AND (method <> 'NATURAL' OR (buck_id IS NOT NULL AND semen_sire_name IS NULL)) "
            "AND (semen_sire_name IS NULL OR method IN ('AI', 'AI_SEXED')))",
            name="ck_breeding_records_sire_identity",
        ),
        # Nobody on the farm saw an off-farm service, so its date is always
        # an estimate.
        CheckConstraint(
            "service_origin = 'HERD' OR service_date_estimated IS TRUE",
            name="ck_breeding_records_estimated_origin",
        ),
        # An estimated service is recorded already confirmed pregnant: it
        # never waits for a scan (PENDING) and never fails one (FAILED). A
        # loss makes it ABORTED. UNASSESSED (quarantine-v2 round B, repair 5):
        # the scan that alone recorded it was corrected, or the vet found the
        # estimate wrong: she was never known to be pregnant, so no loss is
        # invented (services/quarantine_pregnancy).
        CheckConstraint(
            "service_date_estimated IS FALSE OR outcome IN "
            "('CONFIRMED_PREGNANT', 'ABORTED', 'UNASSESSED')",
            name="ck_breeding_records_estimated_outcome",
        ),
        CheckConstraint(
            f"confirmed_by IS NULL OR confirmed_by IN ({sql_in_values(PregnancyConfirmedBy)})",
            name="ck_breeding_records_confirmed_by",
        ),
        CheckConstraint(
            f"outcome IN ({sql_in_values(BreedingOutcome)})",
            name="ck_breeding_records_outcome",
        ),
        CheckConstraint(
            "heat_cycle_number BETWEEN 1 AND 99",
            name="ck_breeding_records_heat_cycle",
        ),
        CheckConstraint(
            "doe_id <> buck_id",
            name="ck_breeding_records_distinct_parents",
        ),
        CheckConstraint(
            "ultrasound_date IS NULL OR ultrasound_date >= breeding_date",
            name="ck_breeding_records_ultrasound_date",
        ),
        CheckConstraint(
            "ultrasound_result_date IS NULL OR ultrasound_result_date >= breeding_date",
            name="ck_breeding_records_result_date",
        ),
        CheckConstraint(
            "ultrasound_result_date IS NULL OR ultrasound_date IS NULL OR "
            "ultrasound_result_date >= ultrasound_date",
            name="ck_breeding_records_result_after_plan",
        ),
        CheckConstraint(
            "ultrasound_result_date IS NULL OR ultrasound_result_date <= breeding_date + 200",
            name="ck_breeding_records_result_within_max_gestation",
        ),
        CheckConstraint(
            "expected_kidding_date IS NULL OR expected_kidding_date > breeding_date",
            name="ck_breeding_records_expected_date",
        ),
        CheckConstraint(
            # Goat litters reach quadruplets (GOAT_PROFILE.max_litter_size = 4).
            "kid_count_detected IS NULL OR kid_count_detected BETWEEN 1 AND 4",
            name="ck_breeding_records_kid_count",
        ),
        # UNASSESSED shares PENDING's shape on purpose: closing an unassessable
        # service must not invent a scan that never happened.
        CheckConstraint(
            "(outcome IN ('PENDING', 'UNASSESSED') AND ultrasound_done IS FALSE "
            "AND pregnant IS NULL "
            "AND kid_count_detected IS NULL AND ultrasound_result_date IS NULL) OR "
            "(outcome = 'CONFIRMED_PREGNANT' AND ultrasound_done IS TRUE "
            "AND pregnant IS TRUE) OR "
            "(outcome = 'FAILED' AND ultrasound_done IS TRUE AND pregnant IS FALSE "
            "AND kid_count_detected IS NULL) OR "
            "(outcome = 'ABORTED' AND pregnant IS FALSE)",
            name="ck_breeding_records_outcome_state",
        ),
        CheckConstraint(
            "(outcome = 'CONFIRMED_PREGNANT' AND expected_kidding_date IS NOT NULL) OR "
            "(outcome IN ('PENDING', 'FAILED', 'UNASSESSED') AND expected_kidding_date IS NULL) OR "
            "outcome = 'ABORTED'",
            name="ck_breeding_records_expected_state",
        ),
        ForeignKeyConstraint(
            ["farm_id", "doe_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_breeding_records_farm_doe",
        ),
        ForeignKeyConstraint(
            ["farm_id", "buck_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_breeding_records_farm_buck",
        ),
        Index(
            "uq_breeding_open_pregnancy",
            "doe_id",
            unique=True,
            postgresql_where=text("outcome = 'PENDING'"),
        ),
        Index("ix_breeding_records_breeding_date", "breeding_date"),
        Index("ix_breeding_records_doe_date_id", "doe_id", "breeding_date", "id"),
        Index("ix_breeding_records_expected_kidding_date", "expected_kidding_date"),
        Index("ix_breeding_records_loss_date", "loss_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # closes the backdating blind spot — same-day entry and a backdated record are now
    # distinguishable.
    created_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"), index=True)
    # doe_id single dropped: ix_breeding_records_doe_date_id leads with doe_id and serves every
    # per-doe history probe plus the animals-FK enforcement scan.
    doe_id: Mapped[int] = mapped_column(ForeignKey("animals.id"))
    # Herd sire for NATURAL service. NULL is legal only for AI methods, where
    # the sire is a semen bull named in semen_sire_name (or unrecorded), and
    # for an off-farm (EXTERNAL) service, whose buck is not a herd animal.
    buck_id: Mapped[int | None] = mapped_column(ForeignKey("animals.id"), index=True)
    # Semen bull identity (name/bull code) for AI / sexed-semen services.
    semen_sire_name: Mapped[str | None] = mapped_column(String(120))
    # breeding-01: HERD (a herd buck, or a legacy AI record) or EXTERNAL (the
    # seller's or a neighbour's buck). See ServiceOrigin.
    service_origin: Mapped[str] = mapped_column(
        String(10), default=ServiceOrigin.HERD.value, server_default=text("'HERD'")
    )
    # The breeding_date is an estimate (a pregnancy recorded from the seller's
    # "months pregnant", an expected kidding date or a scan's foetal age), not
    # an observed service. Such a row is created CONFIRMED_PREGNANT and is
    # left out of the conception KPIs, the buck's open-service count, the
    # simulation calibration and the purchase-date chronology.
    service_date_estimated: Mapped[bool] = mapped_column(default=False, server_default="false")
    # Whose word the pregnancy rests on (PregnancyConfirmedBy; NULL: a farm
    # service, or an older record). The seller's word never ends the vet's
    # 'visibly late in pregnancy' look (quarantine-v2 round B, repair 5).
    confirmed_by: Mapped[str | None] = mapped_column(String(12))
    # What is known about an off-farm buck (EXTERNAL rows only).
    external_sire_note: Mapped[str | None] = mapped_column(String(120))
    external_sire_breed: Mapped[str | None] = mapped_column(String(80))
    breeding_date: Mapped[date]
    method: Mapped[str] = mapped_column(String(10), default=BreedingMethod.NATURAL.value)
    heat_cycle_number: Mapped[int] = mapped_column(default=1)
    ultrasound_date: Mapped[date | None]  # planned: breeding_date + 32
    ultrasound_result_date: Mapped[date | None]
    ultrasound_done: Mapped[bool] = mapped_column(default=False)
    pregnant: Mapped[bool | None]
    kid_count_detected: Mapped[int | None]  # 1-4 detected kids (goat quadruplet ceiling)
    expected_kidding_date: Mapped[date | None]  # breeding_date + 150
    outcome: Mapped[str] = mapped_column(String(20), default=BreedingOutcome.PENDING.value)
    loss_date: Mapped[date | None]
    loss_cause: Mapped[str | None] = mapped_column(String(40))
    loss_notes: Mapped[str | None] = mapped_column(Text)
    loss_recorded_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    loss_recorded_at: Mapped[datetime | None]
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    doe: Mapped[Animal] = relationship(
        foreign_keys="BreedingRecord.doe_id", back_populates="breedings_as_doe"
    )
    buck: Mapped[Animal] = relationship(foreign_keys="BreedingRecord.buck_id")
    kidding_record: Mapped[KiddingRecord | None] = relationship(
        back_populates="breeding_record",
        foreign_keys="KiddingRecord.breeding_record_id",
        uselist=False,
    )


class BreedingRecordAudit(Base):
    """Append-only history of a breeding record's pregnancy-check facts
    (breeding-04).

    RECHECK_SCHEDULED: a check that could not tell (an inconclusive scan,
    ``evidence_date``) moved the planned check to ``recheck_on``; the record
    stayed PENDING. ``previous_values`` keeps the planned date it replaced and
    the ULTRASOUND duties it closed. RESULT_CORRECTED: a scan, its correction
    or the vet's word re-dated an estimated pregnancy, closed it or opened it
    again (quarantine-v2 round B, repair 5; services/quarantine_pregnancy),
    with the reason and, in ``previous_values``, what it replaced. The owner's
    correction of a recorded result (breeding-04 phase B) will write it too,
    with the later open service it may close (``superseded_record_id``).

    The trigger installed by revision f2a4c6e8b0d3 refuses every UPDATE and
    every DELETE while the record it describes still exists, so the history
    leaves only with its record (a farm purge deletes breeding records, and
    these rows go with them through the cascading foreign keys).
    """

    __tablename__ = "breeding_record_audit"
    __table_args__ = (
        ForeignKeyConstraint(
            ["farm_id", "breeding_record_id"],
            ["breeding_records.farm_id", "breeding_records.id"],
            name="fk_breeding_record_audit_record",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["farm_id", "superseded_record_id"],
            ["breeding_records.farm_id", "breeding_records.id"],
            name="fk_breeding_record_audit_superseded",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            f"action IN ({sql_in_values(BreedingAuditAction)})",
            name="ck_breeding_record_audit_action",
        ),
        CheckConstraint(
            f"from_outcome IN ({sql_in_values(BreedingOutcome)})",
            name="ck_breeding_record_audit_from_outcome",
        ),
        CheckConstraint(
            f"to_outcome IN ({sql_in_values(BreedingOutcome)})",
            name="ck_breeding_record_audit_to_outcome",
        ),
        CheckConstraint(
            "jsonb_typeof(previous_values) = 'object'",
            name="ck_breeding_record_audit_previous_values",
        ),
        CheckConstraint(
            "reason IS NULL OR (btrim(reason) <> '' AND char_length(reason) <= 4000)",
            name="ck_breeding_record_audit_reason",
        ),
        # A recheck leaves the record open and names its new check day, after
        # the scan that could not tell; a correction names why.
        CheckConstraint(
            "(action = 'RECHECK_SCHEDULED' AND from_outcome = 'PENDING' "
            "AND to_outcome = 'PENDING' AND recheck_on IS NOT NULL "
            "AND recheck_on > evidence_date AND superseded_record_id IS NULL) OR "
            "(action = 'RESULT_CORRECTED' AND recheck_on IS NULL AND reason IS NOT NULL)",
            name="ck_breeding_record_audit_shape",
        ),
        CheckConstraint(
            "superseded_record_id IS NULL OR superseded_record_id <> breeding_record_id",
            name="ck_breeding_record_audit_superseded_other",
        ),
        Index(
            "ix_breeding_record_audit_farm_record",
            "farm_id",
            "breeding_record_id",
            "id",
        ),
        Index(
            "ix_breeding_record_audit_farm_superseded",
            "farm_id",
            "superseded_record_id",
            postgresql_where=text("superseded_record_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    breeding_record_id: Mapped[int]
    action: Mapped[str] = mapped_column(String(20))
    from_outcome: Mapped[str] = mapped_column(String(20))
    to_outcome: Mapped[str] = mapped_column(String(20))
    # The facts the action replaced (a recheck: the planned check date and
    # the closed duties' ids), as JSON-safe values.
    previous_values: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    # The day of the observation the action rests on (a recheck: the scan
    # that could not tell).
    evidence_date: Mapped[date]
    recheck_on: Mapped[date | None]
    reason: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    acted_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    superseded_record_id: Mapped[int | None]


class KiddingRecord(Base):
    __tablename__ = "kidding_records"
    # One kidding per pregnancy — backs the router's check-then-act with a
    # real constraint so a concurrent double-submit can't duplicate kids.
    __table_args__ = (
        UniqueConstraint("breeding_record_id", name="uq_kidding_breeding_record"),
        UniqueConstraint("farm_id", "id", name="uq_kidding_records_farm_id_id"),
        CheckConstraint(
            f"ease IN ({sql_in_values(KiddingEase)})",
            name="ck_kidding_records_ease",
        ),
        # kidding-litter-and-colostrum (register Q4, H06-PARTIAL): NULL on a
        # record from before the dam's status was stored.
        CheckConstraint(
            f"dam_et_status IS NULL OR dam_et_status IN ({sql_in_values(DamVaccineStatus)})",
            name="ck_kidding_records_dam_et_status",
        ),
        CheckConstraint(
            f"dam_tt_status IS NULL OR dam_tt_status IN ({sql_in_values(DamVaccineStatus)})",
            name="ck_kidding_records_dam_tt_status",
        ),
        # The litter's coccidiosis confirmation (LITTER-CHECKS problem window)
        # comes on or after its kidding, with who recorded it and when.
        CheckConstraint(
            "coccidiosis_confirmed_on IS NULL OR coccidiosis_confirmed_on >= date",
            name="ck_kidding_records_coccidiosis_after_kidding",
        ),
        CheckConstraint(
            "(coccidiosis_confirmed_on IS NULL) = (coccidiosis_recorded_at IS NULL)",
            name="ck_kidding_records_coccidiosis_recorded",
        ),
        ForeignKeyConstraint(
            ["farm_id", "doe_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_kidding_records_farm_doe",
        ),
        ForeignKeyConstraint(
            ["farm_id", "breeding_record_id"],
            ["breeding_records.farm_id", "breeding_records.id"],
            name="fk_kidding_records_farm_breeding_record",
        ),
        Index("ix_kidding_records_doe_id", "doe_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # closes the backdating blind spot — same-day entry and a backdated record are now
    # distinguishable.
    created_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"), index=True)
    doe_id: Mapped[int] = mapped_column(ForeignKey("animals.id"))
    date: Mapped[date]
    breeding_record_id: Mapped[int | None] = mapped_column(ForeignKey("breeding_records.id"))
    ease: Mapped[str] = mapped_column(String(10), default=KiddingEase.NORMAL.value)
    # Server-derived litter index for this doe (1 = first kidding). Clients
    # never send it; record_kidding counts her prior KiddingRecords + 1.
    parity: Mapped[int | None]
    # Postpartum care facts: NULL = not recorded (kept NULL on legacy rows).
    placenta_passed: Mapped[bool | None]
    mastitis_suspected: Mapped[bool] = mapped_column(default=False, server_default="false")
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # kidding-litter-and-colostrum: the dam's ET and tetanus status at this
    # kidding (DamVaccineStatus; services/vaccine_course.dam_boosted), stored
    # once by record_kidding. Each kid's colostral ET protection follows from
    # the ET status (KidEntry.colostral_et_protected).
    dam_et_status: Mapped[str | None] = mapped_column(String(12))
    dam_tt_status: Mapped[str | None] = mapped_column(String(12))
    # LITTER-CHECKS: coccidiosis confirmed in this litter (scours with oocysts
    # or a post-mortem), the date of the finding. Its window's other litters,
    # this year and next, get toltrazuril 20 mg/kg once at their day-28 check
    # for each kid up to 6 weeks and 20 kg not yet treated; this litter's own
    # check only when its kids were under 3 weeks old on that date, below the
    # pen treatment's floor (services/kidding.in_coccidiosis_problem_window).
    coccidiosis_confirmed_on: Mapped[dt.date | None]
    coccidiosis_recorded_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    coccidiosis_recorded_at: Mapped[datetime | None]

    doe: Mapped[Animal] = relationship(foreign_keys=[doe_id])
    breeding_record: Mapped[BreedingRecord | None] = relationship(
        back_populates="kidding_record", foreign_keys=[breeding_record_id]
    )
    kids: Mapped[list[KidEntry]] = relationship(
        back_populates="kidding_record",
        cascade="all, delete-orphan",
        foreign_keys="KidEntry.kidding_record_id",
    )


class KidEntry(Base):
    __tablename__ = "kid_entries"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({sql_in_values(KidStatus)})",
            name="ck_kid_entries_status",
        ),
        CheckConstraint(
            "(status = 'DIED' AND mortality_reported_at IS NOT NULL) OR "
            "(status <> 'DIED' AND mortality_reported_at IS NULL)",
            name="ck_kid_entries_mortality_matches_status",
        ),
        CheckConstraint(f"sex IN ({sql_in_values(Sex)})", name="ck_kid_entries_sex"),
        # kidding-litter-and-colostrum: a stillborn kid never nursed, so it
        # carries no colostral protection, like its other care facts.
        CheckConstraint(
            "status <> 'STILLBORN' OR colostral_et_protected IS NULL",
            name="ck_kid_entries_stillborn_no_colostral_flag",
        ),
        CheckConstraint(
            "birth_weight IS NULL OR "
            "(birth_weight BETWEEN 0 AND 1000 AND "
            "birth_weight::text NOT IN ('NaN', 'Infinity', '-Infinity'))",
            name="ck_kid_entries_birth_weight",
        ),
        ForeignKeyConstraint(
            ["farm_id", "kidding_record_id"],
            ["kidding_records.farm_id", "kidding_records.id"],
            name="fk_kid_entries_farm_kidding_record",
        ),
        ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_kid_entries_farm_animal",
        ),
        # Covers the composite FK's reverse lookups (animal -> its birth-row)
        # and the tenant joins that scan kid_entries by (farm_id, animal_id).
        Index("ix_kid_entries_farm_animal", "farm_id", "animal_id"),
        Index(
            "uq_kid_entries_farm_tag",
            "farm_id",
            "tag",
            unique=True,
            # `tag IS NOT NULL` only: PostgreSQL's predicate-implication
            # prover derives that from the strict `tag = $1`, but it cannot
            # derive `btrim(tag) <> ''`. With the extra arm the index was
            # ineligible for the one query that needs it — the BEFORE INSERT
            # trigger on `animals` checking this farm's stillborn tags — so
            # every animal insert seq-scanned the farm's whole kid_entries
            # (20k rows: 748 buffers / 2.5ms, versus 3 buffers / 0.014ms
            # through the index). The dropped arm was dead weight regardless:
            # every writer stores `tag or None`, so a blank tag never lands.
            postgresql_where=text("tag IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # closes the backdating blind spot — same-day entry and a backdated record are now
    # distinguishable.
    created_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"), index=True)
    kidding_record_id: Mapped[int] = mapped_column(ForeignKey("kidding_records.id"), index=True)
    tag: Mapped[str | None] = mapped_column(String(50))
    sex: Mapped[str] = mapped_column(String(1))
    # Exact numeric like Animal.birth_weight / WeightRecord.weight_kg.
    birth_weight: Mapped[float | None] = mapped_column(Numeric(8, 2, asdecimal=False))
    status: Mapped[str] = mapped_column(String(10), default=KidStatus.ALIVE.value)
    mortality_reported_at: Mapped[date | None]
    # Neonatal care facts: NULL = not recorded (legacy rows / skipped checks);
    # stillborn kids keep both NULL by schema validation.
    colostrum_within_2h: Mapped[bool | None]
    navel_dipped: Mapped[bool | None]
    # Dam refused to nurse this kid — triggers the bottle-feed support duty.
    dam_rejected: Mapped[bool] = mapped_column(default=False, server_default="false")
    # kidding-litter-and-colostrum (register Q6 kid programme): the kid is
    # protected against ET through its dam's colostrum: the dam was BOOSTED,
    # the kid had colostrum within 2 h and the dam did not reject it. False
    # puts its ET in its first week (the day-7 duty); NULL for a stillborn kid
    # and on a record from before it was stored.
    colostral_et_protected: Mapped[bool | None]
    animal_id: Mapped[int | None] = mapped_column(ForeignKey("animals.id"))  # auto-created Animal

    kidding_record: Mapped[KiddingRecord] = relationship(
        back_populates="kids", foreign_keys=[kidding_record_id]
    )
    animal: Mapped[Animal | None] = relationship(foreign_keys=[animal_id])


Index(
    "ix_breeding_records_farm_confirmed_doe_date_id",
    BreedingRecord.farm_id,
    BreedingRecord.doe_id,
    BreedingRecord.breeding_date.desc(),
    BreedingRecord.id.desc(),
    postgresql_where=text("outcome = 'CONFIRMED_PREGNANT'"),
)
Index(
    "ix_breeding_records_farm_confirmed_due_id",
    BreedingRecord.farm_id,
    BreedingRecord.expected_kidding_date,
    BreedingRecord.id,
    postgresql_include=["doe_id"],
    postgresql_where=text("outcome = 'CONFIRMED_PREGNANT'"),
)
