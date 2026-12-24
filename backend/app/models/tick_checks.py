"""Tick checks of a pen's acaricide treatment (medicine-fu-01, migration
a1c3e5f7b9d2).

Principles audit pa-27 part 2 and owner decision OD-7: before a pen (or a
quarantine batch) is treated for ticks, the crew counts the live adult ticks
on 5 goats, by ear tag (``tick_check_goats``), and 5 to 7 days later a recheck
duty counts them again. The verdict (models/medicine_reference.tick_verdict)
says whether the drug worked; a FAILED verdict on a counted check moves the
farm's tick drug from the pyrethroids to amitraz, then to the drug the vet
names (farm_tick_drug), for every class the check's treatment gave.

A check belongs to the health record entry that treated the pen
(``entry_id``) and names its pen or batch, treatment day, drugs and classes,
the crew's answer (COUNTED, NOT_COUNTED, NO_TICKS, TEST_DIP), the recheck
window and duty, and, once rechecked, the result. A voided record entry
voids its check (services/health_void); a wrong recheck is voided by the
owner (or the rechecker the same farm day) with a reason, and the result it
held is kept in ``tick_check_audit``, which the database keeps append-only
while its check exists.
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
from .enums import Bucket, sql_in_values
from .medicine_reference import (
    ACARICIDE_CLASSES,
    ACARICIDES,
    RECHECKED_TICK_ANSWERS,
    TICK_CHECK_ANSWERS,
    TICK_CHECK_GOATS,
    TICK_COUNT_MAX,
    TICK_RESULTS,
    TICK_UNCLEAR_REASONS,
    json_array_literal,
)

TICK_CHECK_VOID_REASON_LENGTH = 255
TICK_AUDIT_ACTIONS: tuple[str, ...] = ("VOID_RECHECK",)


class TickCheck(Base):
    """One pen's (or batch's) tick check of one acaricide treatment."""

    __tablename__ = "tick_checks"
    __table_args__ = (
        UniqueConstraint("farm_id", "id", name="uq_tick_checks_farm_id_id"),
        ForeignKeyConstraint(
            ["farm_id", "entry_id"],
            ["health_events.farm_id", "health_events.id"],
            name="fk_tick_checks_farm_entry",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["farm_id", "purchase_batch_id"],
            ["purchase_batches.farm_id", "purchase_batches.id"],
            name="fk_tick_checks_farm_purchase_batch",
        ),
        # PG14 has no column-list ON DELETE SET NULL: the purge of an old
        # terminal duty nulls task_id through the single-column key, and the
        # tenant key (MATCH SIMPLE) is then not checked. The tenant key is
        # checked at commit: a NO ACTION key checked at the end of the DELETE
        # statement fires in trigger-name order, possibly before the SET NULL
        # (tests/test_medicine_fu_01_migration.py deletes such a duty).
        ForeignKeyConstraint(
            ["farm_id", "task_id"],
            ["tasks.farm_id", "tasks.id"],
            name="fk_tick_checks_farm_task",
            deferrable=True,
            initially="DEFERRED",
        ),
        CheckConstraint(
            "(bucket IS NULL) <> (purchase_batch_id IS NULL)",
            name="ck_tick_checks_scope",
        ),
        CheckConstraint(
            f"bucket IS NULL OR bucket IN ({sql_in_values(Bucket)})",
            name="ck_tick_checks_bucket",
        ),
        CheckConstraint(
            f"answer IN ({sql_in_values(TICK_CHECK_ANSWERS)})",
            name="ck_tick_checks_answer",
        ),
        CheckConstraint(
            "jsonb_typeof(substances) = 'array' AND jsonb_array_length(substances) > 0 AND "
            f"substances <@ '{json_array_literal(ACARICIDES)}'::jsonb",
            name="ck_tick_checks_substances",
        ),
        CheckConstraint(
            "jsonb_typeof(classes) = 'array' AND jsonb_array_length(classes) > 0 AND "
            f"classes <@ '{json_array_literal(ACARICIDE_CLASSES)}'::jsonb",
            name="ck_tick_checks_classes",
        ),
        CheckConstraint(
            f"(answer IN ({sql_in_values(RECHECKED_TICK_ANSWERS)})) = "
            "(recheck_from IS NOT NULL AND recheck_to IS NOT NULL)",
            name="ck_tick_checks_recheck_window_present",
        ),
        CheckConstraint(
            "recheck_from IS NULL OR (recheck_from > treated_on AND recheck_to >= recheck_from)",
            name="ck_tick_checks_recheck_window",
        ),
        CheckConstraint(
            "(result IS NULL) = (counted_on IS NULL) AND (result IS NULL) = (rechecked_at IS NULL)",
            name="ck_tick_checks_result_stamp",
        ),
        CheckConstraint(
            f"result IS NULL OR result IN ({sql_in_values(TICK_RESULTS)})",
            name="ck_tick_checks_result",
        ),
        CheckConstraint(
            f"result IS NULL OR answer IN ({sql_in_values(RECHECKED_TICK_ANSWERS)})",
            name="ck_tick_checks_result_answer",
        ),
        CheckConstraint(
            "result IS DISTINCT FROM 'FAILED' OR (answer = 'COUNTED' AND application_ok "
            "AND efficacy_percent IS NOT NULL)",
            name="ck_tick_checks_failed",
        ),
        CheckConstraint(
            "counted_on IS NULL OR (counted_on >= recheck_from AND counted_on <= recheck_to)",
            name="ck_tick_checks_counted_on",
        ),
        CheckConstraint(
            "(result IS NOT DISTINCT FROM 'UNCLEAR') = (unclear_reason IS NOT NULL)",
            name="ck_tick_checks_unclear_reason",
        ),
        CheckConstraint(
            f"unclear_reason IS NULL OR unclear_reason IN ({sql_in_values(TICK_UNCLEAR_REASONS)})",
            name="ck_tick_checks_unclear_reason_value",
        ),
        CheckConstraint(
            "efficacy_percent IS NULL OR "
            "(efficacy_percent >= -99999.9 AND efficacy_percent <= 100)",
            name="ck_tick_checks_efficacy",
        ),
        CheckConstraint(
            "(voided_at IS NULL) = (void_reason IS NULL) AND "
            "(void_reason IS NULL OR btrim(void_reason) <> '')",
            name="ck_tick_checks_void_state",
        ),
        Index(
            "ix_tick_checks_farm_failed",
            "farm_id",
            postgresql_where=text("voided_at IS NULL AND result = 'FAILED'"),
        ),
        Index(
            "ix_tick_checks_farm_scope_treated",
            "farm_id",
            "bucket",
            "purchase_batch_id",
            "treated_on",
        ),
        Index("ix_tick_checks_farm_entry", "farm_id", "entry_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    # The treatment record entry (health_events.entry_id of its rows).
    entry_id: Mapped[int] = mapped_column(Integer)
    bucket: Mapped[str | None] = mapped_column(String(30))
    purchase_batch_id: Mapped[int | None] = mapped_column(Integer)
    # The latest last dose day of the record's acaricide rows.
    treated_on: Mapped[date] = mapped_column(Date)
    substances: Mapped[list[str]] = mapped_column(JSONB)
    classes: Mapped[list[str]] = mapped_column(JSONB)
    answer: Mapped[str] = mapped_column(String(12))
    recheck_from: Mapped[date | None] = mapped_column(Date)
    recheck_to: Mapped[date | None] = mapped_column(Date)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    result: Mapped[str | None] = mapped_column(String(8))
    unclear_reason: Mapped[str | None] = mapped_column(String(20))
    efficacy_percent: Mapped[Decimal | None] = mapped_column(Numeric(6, 1))
    counted_on: Mapped[date | None] = mapped_column(Date)
    application_ok: Mapped[bool | None] = mapped_column(Boolean)
    rechecked_at: Mapped[datetime | None]
    rechecked_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    voided_at: Mapped[datetime | None]
    void_reason: Mapped[str | None] = mapped_column(String(TICK_CHECK_VOID_REASON_LENGTH))
    created_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))


# The list of a farm's checks pages newest treatment first.
Index(
    "ix_tick_checks_farm_treated_id",
    TickCheck.farm_id,
    TickCheck.treated_on.desc(),
    TickCheck.id.desc(),
)


class TickCheckGoat(Base):
    """One marked goat of a tick check: its own acaricide row of the record,
    its live adult ticks before (COUNTED) and at the recheck, and whether it
    had left the herd by the recount (decided by the server from its
    status)."""

    __tablename__ = "tick_check_goats"
    __table_args__ = (
        UniqueConstraint("check_id", "animal_id", name="uq_tick_check_goats_animal"),
        ForeignKeyConstraint(
            ["farm_id", "check_id"],
            ["tick_checks.farm_id", "tick_checks.id"],
            name="fk_tick_check_goats_check",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["farm_id", "health_event_id", "animal_id"],
            ["health_events.farm_id", "health_events.id", "health_events.animal_id"],
            name="fk_tick_check_goats_event",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            f"position BETWEEN 1 AND {TICK_CHECK_GOATS}", name="ck_tick_check_goats_position"
        ),
        CheckConstraint(
            f"ticks_before IS NULL OR ticks_before BETWEEN 1 AND {TICK_COUNT_MAX}",
            name="ck_tick_check_goats_before",
        ),
        CheckConstraint(
            f"ticks_after IS NULL OR ticks_after BETWEEN 0 AND {TICK_COUNT_MAX}",
            name="ck_tick_check_goats_after",
        ),
        CheckConstraint(
            "NOT (departed AND ticks_after IS NOT NULL)",
            name="ck_tick_check_goats_departed",
        ),
    )

    check_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    position: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    animal_id: Mapped[int] = mapped_column(Integer)
    health_event_id: Mapped[int] = mapped_column(Integer)
    ticks_before: Mapped[int | None] = mapped_column(SmallInteger)
    ticks_after: Mapped[int | None] = mapped_column(SmallInteger)
    departed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


class TickCheckAudit(Base):
    """A voided recheck result (VOID_RECHECK): the result, counts, count day
    and application answer it held, the reason and who voided it.

    The trigger installed by revision a1c3e5f7b9d2 refuses every UPDATE, and
    every DELETE while its check still exists (a farm purge deletes the
    checks; these rows then go with them through the cascading key)."""

    __tablename__ = "tick_check_audit"
    __table_args__ = (
        ForeignKeyConstraint(
            ["farm_id", "check_id"],
            ["tick_checks.farm_id", "tick_checks.id"],
            name="fk_tick_check_audit_check",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            f"action IN ({sql_in_values(TICK_AUDIT_ACTIONS)})", name="ck_tick_check_audit_action"
        ),
        CheckConstraint(
            "jsonb_typeof(old_values) = 'object'", name="ck_tick_check_audit_old_values"
        ),
        CheckConstraint(
            "btrim(reason) <> ''",
            name="ck_tick_check_audit_reason",
        ),
        Index("ix_tick_check_audit_farm_check", "farm_id", "check_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    check_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(20))
    old_values: Mapped[dict[str, object]] = mapped_column(JSONB)
    reason: Mapped[str] = mapped_column(String(TICK_CHECK_VOID_REASON_LENGTH))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    acted_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
