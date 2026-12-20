"""Health."""

from __future__ import annotations

import datetime as dt
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql.elements import ColumnElement

from ..db import Base
from ..utils import today, utcnow
from .enums import (
    SCHEDULE_EVENT_TYPES,
    AdministrationRoute,
    HealthEventType,
    PrecreditRule,
    ProgrammeTier,
    sql_in_values,
)

if TYPE_CHECKING:
    from .animals import Animal


class HealthEvent(Base):
    __tablename__ = "health_events"
    __table_args__ = (
        UniqueConstraint("farm_id", "id", name="uq_health_events_farm_id_id"),
        UniqueConstraint("farm_id", "id", "animal_id", name="uq_health_events_farm_id_animal"),
        ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_health_events_farm_animal",
        ),
        ForeignKeyConstraint(
            ["farm_id", "purchase_batch_id"],
            ["purchase_batches.farm_id", "purchase_batches.id"],
            name="fk_health_events_farm_purchase_batch",
        ),
        CheckConstraint(
            "cost IS NULL OR cost >= 0",
            name="ck_health_events_cost_nonneg",
        ),
        CheckConstraint(
            f"type IN ({sql_in_values(HealthEventType)})",
            name="ck_health_events_type",
        ),
        CheckConstraint(
            f"route IS NULL OR route IN ({sql_in_values(AdministrationRoute)})",
            name="ck_health_events_route",
        ),
        CheckConstraint(
            "animal_id IS NOT NULL OR purchase_batch_id IS NOT NULL",
            name="ck_health_events_target",
        ),
        CheckConstraint(
            "cost IS NULL OR cost <= 1000000000",
            name="ck_health_events_cost_bounded",
        ),
        CheckConstraint(
            "next_due_date IS NULL OR next_due_date > date",
            name="ck_health_events_next_due_after_event",
        ),
        CheckConstraint(
            "next_due_date IS NULL OR "
            "(schedule_template_name IS NOT NULL "
            "AND btrim(schedule_template_name) <> '' "
            "AND next_due_authority IS NOT NULL "
            "AND btrim(next_due_authority) <> '')",
            name="ck_health_events_next_due_provenance",
        ),
        # health-07: a TREATMENT record may cite a TREATMENT programme (the
        # anti-coccidial drench, vaccine_templates.event_type);
        # services/health.validated_template matches the two types.
        CheckConstraint(
            f"schedule_template_id IS NULL OR type IN ({sql_in_values(SCHEDULE_EVENT_TYPES)})",
            name="ck_health_events_schedule_template_type",
        ),
        CheckConstraint(
            "product_manufactured_on IS NULL OR product_manufactured_on <= date",
            name="ck_health_events_manufactured_before_event",
        ),
        CheckConstraint(
            "product_expires_on IS NULL OR product_expires_on >= date",
            name="ck_health_events_expiry_after_event",
        ),
        CheckConstraint(
            "product_manufactured_on IS NULL OR product_expires_on IS NULL OR "
            "product_expires_on >= product_manufactured_on",
            name="ck_health_events_product_date_order",
        ),
        CheckConstraint(
            "vaccine_valid_until IS NULL OR vaccine_valid_until >= date",
            name="ck_health_events_validity_after_event",
        ),
        CheckConstraint(
            "vaccine_valid_until IS NULL OR product_expires_on IS NULL OR "
            "vaccine_valid_until <= product_expires_on",
            name="ck_health_events_validity_before_expiry",
        ),
        CheckConstraint(
            "withdrawal_until IS NULL OR withdrawal_until >= date",
            name="ck_health_events_withdrawal_after_event",
        ),
        # Health events are immutable through the application and an active
        # withdrawal blocks every sale/cull path.  Keep a mistyped future year
        # from permanently stranding an otherwise marketable animal even when
        # an out-of-process writer bypasses Pydantic validation.
        CheckConstraint(
            "withdrawal_until IS NULL OR withdrawal_until <= date + 730",
            name="ck_health_events_withdrawal_within_max",
        ),
        # Same immutability argument for the schedule side: next_due_date is
        # the anchor the recurring duty is spawned from, so a mistyped far
        # future would pin a farm's schedule — and its generated duties —
        # decades out with no correction path. Ten years dwarfs every seeded
        # cadence (the longest repeat cycle is annual). Schema/validator twin:
        # MAX_NEXT_DUE_DAYS in schemas/health.py.
        CheckConstraint(
            "next_due_date IS NULL OR next_due_date <= date + 3650",
            name="ck_health_events_next_due_bounded",
        ),
        CheckConstraint(
            "suspected_scheduled_disease IS FALSE OR "
            "(disease_target IS NOT NULL AND btrim(disease_target) <> '')",
            name="ck_health_events_suspected_disease",
        ),
        CheckConstraint(
            "suspected_scheduled_disease IS TRUE OR "
            "(authority_notified_at IS NULL AND isolation_started_at IS NULL)",
            name="ck_health_events_compliance_requires_suspicion",
        ),
        # hfu-09: a wrong record is voided (POST /api/health/events/{id}/void),
        # never edited or deleted. Mirrors ck_transactions_void_state and
        # ck_feeding_records_void_state: all three NULL, or a stamp with a
        # non-blank reason. trg_health_events_void_once (migration
        # f1a3c5e7b9d2) refuses un-voiding, re-voiding and moving a record to
        # another entry.
        CheckConstraint(
            "(voided_at IS NULL AND voided_by_id IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND void_reason IS NOT NULL AND btrim(void_reason) <> '')",
            name="ck_health_events_void_state",
        ),
        # The entry is the first record of its submission, so it never names a
        # later row.
        CheckConstraint(
            "entry_id IS NULL OR entry_id <= id",
            name="ck_health_events_entry_order",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # closes the backdating blind spot — same-day entry and a backdated event are now
    # distinguishable.
    created_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    # farm_id single dropped: ix_health_events_farm_date_id and the uq_health_events_farm_id_id
    # candidate key both lead with farm_id.
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    # animal_id single dropped (same audit): ix_health_events_animal_template_latest
    # leads with animal_id.
    animal_id: Mapped[int | None] = mapped_column(ForeignKey("animals.id"))  # null = batch event
    purchase_batch_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_batches.id"))
    date: Mapped[dt.date] = mapped_column(default=today)
    type: Mapped[str] = mapped_column(String(12))  # HealthEventType enum
    product_name: Mapped[str | None] = mapped_column(String(120))
    disease_target: Mapped[str | None] = mapped_column(String(120))
    dose: Mapped[str | None] = mapped_column(String(60))
    route: Mapped[str | None] = mapped_column(String(20))  # AdministrationRoute enum
    vet_name: Mapped[str | None] = mapped_column(String(120))
    cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    next_due_date: Mapped[dt.date | None]
    # Exact schedule/template linkage prevents a free-text product name from
    # silently satisfying an unrelated scheduled task.
    schedule_template_name: Mapped[str | None] = mapped_column(String(120))
    schedule_template_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "vaccine_templates.id",
            name="fk_health_events_schedule_template",
        )
    )
    next_due_authority: Mapped[str | None] = mapped_column(String(120))
    product_lot: Mapped[str | None] = mapped_column(String(120))
    product_manufactured_on: Mapped[dt.date | None] = mapped_column(Date)
    product_expires_on: Mapped[dt.date | None] = mapped_column(Date)
    vaccine_valid_until: Mapped[dt.date | None] = mapped_column(Date)
    certificate_number: Mapped[str | None] = mapped_column(String(120))
    official_tag_number: Mapped[str | None] = mapped_column(String(80))
    administered_by: Mapped[str | None] = mapped_column(String(120))
    withdrawal_until: Mapped[dt.date | None] = mapped_column(Date)
    suspected_scheduled_disease: Mapped[bool] = mapped_column(Boolean, default=False)
    authority_notified_at: Mapped[dt.date | None] = mapped_column(Date)
    isolation_started_at: Mapped[dt.date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # hfu-09. A voided record stays in the log (struck through) and every
    # dose, withdrawal and chronology reader ignores it: each one filters
    # with live_health_event explicitly (tests/test_health_void_readers.py
    # checks every statement). Naive UTC like every stored timestamp.
    voided_at: Mapped[datetime | None]
    voided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    void_reason: Mapped[str | None] = mapped_column(String(255))
    # The first record's id of the submission this record was entered with
    # (record_health_event; the migration backfills only what it can prove).
    # The submission's expense is one ledger row (source_id = entry_id), so a
    # void can re-book exactly what the entry's live records still carry.
    entry_id: Mapped[int | None] = mapped_column(Integer)

    animal: Mapped[Animal | None] = relationship(foreign_keys=[animal_id])


Index(
    "ix_health_events_animal_template_latest",
    HealthEvent.animal_id,
    HealthEvent.schedule_template_id,
    HealthEvent.date.desc(),
    HealthEvent.id.desc(),
)
# The farm-wide events feed pages with ORDER BY date DESC, id DESC after a
# farm_id equality filter; the plain date index cannot serve that ordering
# tenant-bounded, so every page sorted the farm's whole history.
Index(
    "ix_health_events_farm_date_id",
    HealthEvent.farm_id,
    HealthEvent.date.desc(),
    HealthEvent.id.desc(),
)
# hfu-09: a void finds the rest of its submission (scope 'entry', the ledger).
Index("ix_health_events_farm_entry", HealthEvent.farm_id, HealthEvent.entry_id)
# hfu-09: the schedule's dose evidence reads each animal's newest records of
# any linkage (services/health.load_dose_evidence), an index probe bounded by
# LEGACY_SCHEDULE_SCAN_LIMIT however long the animal's history.
Index(
    "ix_health_events_animal_date_id",
    HealthEvent.animal_id,
    HealthEvent.date.desc(),
    HealthEvent.id.desc(),
)


def live_health_event(event: Any = HealthEvent) -> ColumnElement[bool]:
    """``event`` (HealthEvent or an alias of it) is a live, unvoided record (hfu-09).

    Every dose, withdrawal, chronology and schedule reader puts this clause in
    each statement that reads health records; a history read (the health
    log, the animal profile, the restriction-clear probe, the void's own
    target read) is declared as one. There is no session-wide filter: it
    could not reach the ``exists()`` subqueries and ``INSERT ... SELECT``
    statements the round pre-credits read doses through, so
    tests/test_health_void_readers.py checks every statement instead.
    """
    clause: ColumnElement[bool] = event.voided_at.is_(None)
    return clause


class MovementRestrictionAction(Base):
    """Immutable placement/clearance fact for one restriction episode."""

    __tablename__ = "movement_restriction_actions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_movement_restriction_actions_farm_animal",
        ),
        ForeignKeyConstraint(
            ["farm_id", "health_event_id"],
            ["health_events.farm_id", "health_events.id"],
            name="fk_movement_restriction_actions_farm_health_event",
        ),
        UniqueConstraint(
            "farm_id",
            "animal_id",
            "restriction_version",
            "action",
            name="uq_movement_restriction_action_episode",
        ),
        CheckConstraint(
            "restriction_version >= 1",
            name="ck_movement_restriction_actions_version",
        ),
        CheckConstraint(
            "action IN ('PLACED', 'CLEARED')",
            name="ck_movement_restriction_actions_action",
        ),
        CheckConstraint(
            "btrim(action_reference) <> ''",
            name="ck_movement_restriction_actions_reference",
        ),
        CheckConstraint(
            "action <> 'PLACED' OR (disease_target IS NOT NULL AND btrim(disease_target) <> '')",
            name="ck_movement_restriction_actions_placement_disease",
        ),
        Index(
            "ix_movement_restriction_actions_animal_version",
            "animal_id",
            "restriction_version",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # farm_id single dropped: the uq_movement_restriction_action_episode candidate key leads with
    # farm_id.
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    animal_id: Mapped[int] = mapped_column(ForeignKey("animals.id"), index=True)
    restriction_version: Mapped[int]
    action: Mapped[str] = mapped_column(String(10))
    acted_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    acted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    action_reference: Mapped[str] = mapped_column(String(255))
    disease_target: Mapped[str | None] = mapped_column(String(120))
    health_event_id: Mapped[int | None] = mapped_column(ForeignKey("health_events.id"))


class VaccineTemplate(Base):
    """Seeded reference data: vaccination schedule templates."""

    __tablename__ = "vaccine_templates"
    __table_args__ = (
        UniqueConstraint("name", name="uq_vaccine_templates_name"),
        CheckConstraint(
            "first_dose_age_months IS NULL OR "
            "(first_dose_age_months > 0 AND first_dose_age_months <= 240 AND "
            "first_dose_age_months::text NOT IN ('NaN', 'Infinity', '-Infinity'))",
            name="ck_vaccine_templates_first_age",
        ),
        CheckConstraint(
            "booster_weeks IS NULL OR "
            "(booster_weeks > 0 AND booster_weeks <= 520 AND "
            "booster_weeks::text NOT IN ('NaN', 'Infinity', '-Infinity'))",
            name="ck_vaccine_templates_booster",
        ),
        CheckConstraint(
            "repeat_months IS NULL OR "
            "(repeat_months > 0 AND repeat_months <= 240 AND "
            "repeat_months::text NOT IN ('NaN', 'Infinity', '-Infinity'))",
            name="ck_vaccine_templates_repeat",
        ),
        # health-07 (migration a7c9e1b3d5f8): the programme's tier, the age
        # past which an unrecorded row no longer applies, the event type its
        # doses are recorded as, its herd-round credit rule and whether a dose
        # given young is repeated once older (register H07-TIERS, H07-VALUES,
        # Q1, Q17).
        CheckConstraint(
            f"programme_tier IN ({sql_in_values(ProgrammeTier)})",
            name="ck_vaccine_templates_programme_tier",
        ),
        CheckConstraint(
            "max_age_months IS NULL OR "
            "(max_age_months > 0 AND max_age_months <= 240 AND "
            "max_age_months::text NOT IN ('NaN', 'Infinity', '-Infinity') AND "
            "(first_dose_age_months IS NULL OR max_age_months > first_dose_age_months))",
            name="ck_vaccine_templates_max_age",
        ),
        CheckConstraint(
            f"event_type IN ({sql_in_values(SCHEDULE_EVENT_TYPES)})",
            name="ck_vaccine_templates_event_type",
        ),
        CheckConstraint(
            f"precredit_rule IS NULL OR precredit_rule IN ({sql_in_values(PrecreditRule)})",
            name="ck_vaccine_templates_precredit_rule",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    # Exact numerics (never float8, per the exact-numerics program): the
    # cadences are converted to due dates with Decimal arithmetic, so a
    # drifted 3.999999-week booster would land duties on the wrong day.
    # ``asdecimal=False`` keeps the established float ORM/API contract.
    first_dose_age_months: Mapped[float | None] = mapped_column(
        Numeric(8, 2, asdecimal=False)
    )  # null = pregnancy-linked
    booster_weeks: Mapped[float | None] = mapped_column(Numeric(8, 2, asdecimal=False))
    repeat_months: Mapped[float | None] = mapped_column(Numeric(8, 2, asdecimal=False))
    timing_note: Mapped[str | None] = mapped_column(String(255))
    # ProgrammeTier. Only a CORE row is due by age and interval (OVERDUE on
    # the schedule page) and only a CORE programme with a first-dose age is
    # in the kids' course (services/young_stock.load_course).
    programme_tier: Mapped[str] = mapped_column(
        String(12), default=ProgrammeTier.CORE.value, server_default=text("'CORE'")
    )
    # Past this age a row with no dose is NOT_APPLICABLE (the anti-coccidial
    # drench, 1-6 months). Null: no upper age (the vaccines).
    max_age_months: Mapped[float | None] = mapped_column(Numeric(8, 2, asdecimal=False))
    # The HealthEventType its doses are recorded as: DEWORMING for deworming,
    # TREATMENT for the anti-coccidial drench, VACCINE for every vaccine.
    event_type: Mapped[str] = mapped_column(
        String(12), default=HealthEventType.VACCINE.value, server_default=text("'VACCINE'")
    )
    # PrecreditRule, or null for a programme no herd round asks for.
    precredit_rule: Mapped[str | None] = mapped_column(String(10))
    # PPR and Goat Pox: a dose given under 6 months is repeated once the
    # animal is older (register Q1 juvenile rule: services/health_rounds
    # credits such a dose only while the animal is under 7 months).
    juvenile_revaccination: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )


class HealthRound(Base):
    """A declared cohort and component contract, never retrospective evidence."""

    __tablename__ = "health_rounds"
    __table_args__ = (
        UniqueConstraint("farm_id", "task_id", name="uq_health_rounds_farm_task"),
        ForeignKeyConstraint(
            ["farm_id", "task_id"],
            ["tasks.farm_id", "tasks.id"],
            name="fk_health_rounds_farm_task",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "jsonb_typeof(required_components) = 'array' "
            "AND jsonb_array_length(required_components) > 0",
            name="ck_health_rounds_components",
        ),
    )

    task_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    snapshot_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    required_components: Mapped[list[str]] = mapped_column(JSONB)


class HealthRoundTarget(Base):
    """Initial targets and explicitly justified later additions."""

    __tablename__ = "health_round_targets"
    __table_args__ = (
        UniqueConstraint(
            "farm_id", "task_id", "animal_id", name="uq_health_round_targets_farm_task_animal"
        ),
        ForeignKeyConstraint(
            ["farm_id", "task_id"],
            ["health_rounds.farm_id", "health_rounds.task_id"],
            name="fk_health_round_targets_round",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_health_round_targets_animal",
        ),
        CheckConstraint(
            "(added_by_id IS NULL AND inclusion_reason IS NULL) OR "
            "(added_by_id IS NOT NULL AND inclusion_reason IS NOT NULL "
            "AND btrim(inclusion_reason) <> '')",
            name="ck_health_round_targets_addition",
        ),
    )

    task_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    animal_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    farm_id: Mapped[int] = mapped_column(Integer)
    added_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    added_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    inclusion_reason: Mapped[str | None] = mapped_column(Text)


class HealthRoundCoverage(Base):
    """One actual per-animal event satisfying one declared round component."""

    __tablename__ = "health_round_coverage"
    __table_args__ = (
        ForeignKeyConstraint(
            ["farm_id", "task_id", "animal_id"],
            [
                "health_round_targets.farm_id",
                "health_round_targets.task_id",
                "health_round_targets.animal_id",
            ],
            name="fk_health_round_coverage_target",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["farm_id", "health_event_id", "animal_id"],
            ["health_events.farm_id", "health_events.id", "health_events.animal_id"],
            name="fk_health_round_coverage_event",
        ),
        CheckConstraint("btrim(component) <> ''", name="ck_health_round_coverage_component"),
    )

    task_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    animal_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    component: Mapped[str] = mapped_column(String(120), primary_key=True)
    farm_id: Mapped[int] = mapped_column(Integer)
    health_event_id: Mapped[int] = mapped_column(Integer)
    recorded_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )


class HealthRoundExclusion(Base):
    """Explicit exception to coverage, with a reason and accountable author."""

    __tablename__ = "health_round_exclusions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["farm_id", "task_id", "animal_id"],
            [
                "health_round_targets.farm_id",
                "health_round_targets.task_id",
                "health_round_targets.animal_id",
            ],
            name="fk_health_round_exclusions_target",
            ondelete="CASCADE",
        ),
        CheckConstraint("btrim(reason) <> ''", name="ck_health_round_exclusions_reason"),
    )

    task_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    animal_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    farm_id: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)
    recorded_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    recorded_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
