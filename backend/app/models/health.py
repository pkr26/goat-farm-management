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
    SmallInteger,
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
from .constants import MAX_WITHDRAWAL_DAYS
from .enums import (
    SCHEDULE_EVENT_TYPES,
    AdministrationRoute,
    DeferralReason,
    ExclusionKind,
    FitnessSign,
    HealthEventType,
    PrecreditRule,
    ProgrammeTier,
    sql_in_values,
)
from .medicine_reference import (
    ALL_SUBSTANCES,
    ANTHELMINTIC_CLASSES,
    BETA_LACTAMASE_INHIBITORS,
    CEPHALOSPORINS_3RD_4TH,
    DOSED_ON_MAX_LAG_DAYS,
    DOSING_EVENT_TYPES,
    JUSTIFICATION_KINDS,
    MAX_COURSE_DAYS,
    MAX_JUSTIFICATION_LENGTH,
    MAX_PRESCRIPTION_REF_LENGTH,
    PAPERWORK_SUBSTANCES,
    PRESCRIPTION_STATES,
    PROHIBITED_FOOD_ANIMAL_SUBSTANCES,
    RECOGNISED_ONLY_EVENT_TYPES,
    RESERVE_CODES,
    STORED_CAUTION_KINDS,
    WITHDRAWAL_RULES,
    json_array_literal,
    recognized_substances,
)

if TYPE_CHECKING:
    from .animals import Animal


def default_record_substances(context: Any) -> list[str]:
    """``health_events.substances`` for a row written without them (an ORM
    insert outside the record route, a test fixture): what its product text
    names (and its disease target when it names no product) for the dosing
    types, what a footbath's product text names, nothing for an exam or a
    vaccine (medicine-register, register CAL-BAKRID B). The record route
    always passes the substances it resolved."""
    params = context.get_current_parameters() if context is not None else {}
    event_type = params.get("type")
    product = params.get("product_name")
    if event_type in DOSING_EVENT_TYPES:
        texts = [product] if (product or "").strip() else [params.get("disease_target")]
        return list(recognized_substances(*texts))
    if event_type in RECOGNISED_ONLY_EVENT_TYPES:
        return list(recognized_substances(product))
    return []


def default_prescription_state(context: Any) -> str | None:
    """``health_events.prescription_state`` for a row written without one (an
    ORM insert outside the record route, a test fixture): MISSING when the
    row's substances (those given, else the ones its text names:
    default_record_substances) include an antibiotic, an NSAID, a tick fever
    medicine or a refused drug, else none (medicine-fu-01, pa-22 part 3). So
    every row keeps ck_health_events_prescription_needed; the record route
    always passes the state it decided."""
    params = context.get_current_parameters() if context is not None else {}
    substances = params.get("substances")
    if substances is None:
        substances = default_record_substances(context)
    return "MISSING" if set(substances) & set(PAPERWORK_SUBSTANCES) else None


def _any_of(codes: tuple[str, ...]) -> str:
    """substances names one of ``codes`` (a JSONB ?| test)."""
    return f"substances ?| ARRAY[{sql_in_values(codes)}]"


# herd-round-deferrals-and-spacing: the reasons a dose given anyway overrode.
_DEFERRAL_REASONS_JSON = json_array_literal(tuple(reason.value for reason in DeferralReason))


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
        CheckConstraint(
            "void_asks_again IS NULL OR voided_at IS NOT NULL",
            name="ck_health_events_void_asks_again",
        ),
        CheckConstraint(
            "withheld_classes IS NULL OR (jsonb_typeof(withheld_classes) = 'array' AND "
            f"withheld_classes <@ '{json_array_literal(ANTHELMINTIC_CLASSES)}'::jsonb)",
            name="ck_health_events_withheld_classes",
        ),
        # The entry is the first record of its submission, so it never names a
        # later row.
        CheckConstraint(
            "entry_id IS NULL OR entry_id <= id",
            name="ck_health_events_entry_order",
        ),
        # medicine-register (migration d2f4a6c8e0b3; register CAL-BAKRID B-D).
        # The substances a row gave are the reference's codes.
        CheckConstraint(
            "jsonb_typeof(substances) = 'array' AND "
            f"substances <@ '{json_array_literal(ALL_SUBSTANCES)}'::jsonb",
            name="ck_health_events_substances",
        ),
        # A banned drug is stored only as already given, holding the goat
        # from any sale or cull for the longest withdrawal the app stores.
        CheckConstraint(
            f"NOT (substances ?| ARRAY[{sql_in_values(PROHIBITED_FOOD_ANIMAL_SUBSTANCES)}]) "
            f"OR withdrawal_until = date + {MAX_WITHDRAWAL_DAYS}",
            name="ck_health_events_prohibited_hold",
        ),
        CheckConstraint(
            f"withdrawal_rule IS NULL OR withdrawal_rule IN ({sql_in_values(WITHDRAWAL_RULES)})",
            name="ck_health_events_withdrawal_rule",
        ),
        CheckConstraint(
            "(withdrawal_rule IS NULL) = (withdrawal_rule_until IS NULL)",
            name="ck_health_events_withdrawal_rule_pair",
        ),
        CheckConstraint(
            "withdrawal_rule_until IS NULL OR (withdrawal_rule_until >= date AND "
            f"withdrawal_rule_until <= date + {MAX_WITHDRAWAL_DAYS})",
            name="ck_health_events_withdrawal_rule_until",
        ),
        CheckConstraint(
            "withdrawal_authority IS NULL OR btrim(withdrawal_authority) <> ''",
            name="ck_health_events_withdrawal_authority",
        ),
        # The register's hold may be raised freely; a shorter one needs a
        # vet's authority, on every write path.
        CheckConstraint(
            "withdrawal_rule_until IS NULL OR (withdrawal_until IS NOT NULL AND "
            "(withdrawal_until >= withdrawal_rule_until OR withdrawal_authority IS NOT NULL))",
            name="ck_health_events_withdrawal_lowered",
        ),
        CheckConstraint(
            f"course_days IS NULL OR course_days BETWEEN 2 AND {MAX_COURSE_DAYS}",
            name="ck_health_events_course_days",
        ),
        CheckConstraint(
            "manure_heap_until IS NULL OR manure_heap_until > date",
            name="ck_health_events_manure_heap",
        ),
        CheckConstraint(
            "jsonb_typeof(medicine_cautions) = 'array' AND "
            f"medicine_cautions <@ '{json_array_literal(STORED_CAUTION_KINDS)}'::jsonb",
            name="ck_health_events_medicine_cautions",
        ),
        CheckConstraint(
            f"dosed_on IS NULL OR (dosed_on > date AND dosed_on <= date + {DOSED_ON_MAX_LAG_DAYS})",
            name="ck_health_events_dosed_on",
        ),
        CheckConstraint(
            "NOT no_medicine_given OR (type = 'TREATMENT' AND withdrawal_rule IS NULL "
            "AND substances = '[]'::jsonb)",
            name="ck_health_events_no_medicine_given",
        ),
        # medicine-fu-01 (migration a1c3e5f7b9d2; principles audit pa-22 parts
        # 2-3). An antibiotic, NSAID, tick fever medicine or refused drug is
        # given on the vet's prescription: its row stores how the
        # prescription stands, and no other row does.
        CheckConstraint(
            "prescription_ref IS NULL OR btrim(prescription_ref) <> ''",
            name="ck_health_events_prescription_ref",
        ),
        CheckConstraint(
            "(reserve_justification_kind IS NULL) = (reserve_justification IS NULL) AND "
            "(reserve_justification_kind IS NULL OR "
            f"reserve_justification_kind IN ({sql_in_values(JUSTIFICATION_KINDS)})) AND "
            "(reserve_justification IS NULL OR btrim(reserve_justification) <> '')",
            name="ck_health_events_reserve_justification_pair",
        ),
        CheckConstraint(
            "prescription_state IS NULL OR "
            f"prescription_state IN ({sql_in_values(PRESCRIPTION_STATES)})",
            name="ck_health_events_prescription_state",
        ),
        CheckConstraint(
            f"(prescription_state IS NOT NULL) = ({_any_of(PAPERWORK_SUBSTANCES)})",
            name="ck_health_events_prescription_needed",
        ),
        CheckConstraint(
            "prescription_state IS DISTINCT FROM 'PRESCRIBED' OR "
            "(vet_name IS NOT NULL AND btrim(vet_name) <> '' AND prescription_ref IS NOT NULL)",
            name="ck_health_events_prescribed",
        ),
        CheckConstraint(
            "prescription_state IS NOT NULL OR "
            "(prescription_ref IS NULL AND reserve_justification_kind IS NULL)",
            name="ck_health_events_prescription_facts_scope",
        ),
        # A reserve antibiotic's justification is kept only on a row giving
        # one (AMEG category B), and a prescribed row giving one has it.
        CheckConstraint(
            f"reserve_justification_kind IS NULL OR {_any_of(RESERVE_CODES)}",
            name="ck_health_events_justification_scope",
        ),
        CheckConstraint(
            "prescription_state IS DISTINCT FROM 'PRESCRIBED' OR "
            f"NOT ({_any_of(RESERVE_CODES)}) OR reserve_justification_kind IS NOT NULL",
            name="ck_health_events_reserve_justified",
        ),
        # A third- or fourth-generation cephalosporin with a beta-lactamase
        # inhibitor (AMEG category A) is prescribed only on a culture result.
        CheckConstraint(
            "prescription_state IS DISTINCT FROM 'PRESCRIBED' OR "
            f"NOT ({_any_of(CEPHALOSPORINS_3RD_4TH)} AND "
            f"{_any_of(BETA_LACTAMASE_INHIBITORS)}) OR reserve_justification_kind = 'CULTURE'",
            name="ck_health_events_category_a_culture",
        ),
        # herd-round-deferrals-and-spacing (migration d4f6a8c0e2b5): the
        # deferral reasons a dose given anyway overrode, only on a goat's
        # vaccine record.
        CheckConstraint(
            "jsonb_typeof(deferral_reasons) = 'array' AND "
            f"deferral_reasons <@ '{_DEFERRAL_REASONS_JSON}'::jsonb AND "
            "(deferral_reasons = '[]'::jsonb OR (type = 'VACCINE' AND animal_id IS NOT NULL))",
            name="ck_health_events_deferral_reasons",
        ),
        # quarantine-v2 (R9; migration e7a9c1d3f5b8): a seller's dose, entered
        # from the seller's card, is one animal's VACCINE or DEWORMING record
        # with no batch scope and no cost; 'card seen' only on such a dose.
        # Both are written once, at insert (trg_health_events_seller_dose_fixed).
        CheckConstraint(
            "NOT given_before_purchase OR (animal_id IS NOT NULL AND purchase_batch_id IS NULL "
            "AND type IN ('VACCINE', 'DEWORMING') AND cost IS NULL)",
            name="ck_health_events_given_before_purchase",
        ),
        CheckConstraint(
            "NOT seller_card_seen OR given_before_purchase",
            name="ck_health_events_seller_card_seen",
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
    # The void dialog's 'ask for this dose again' (repair 5 of quarantine-v2
    # round B): False is a person's decision about the voided dose, so no
    # quarantine duty asks this goat for it again (NULL: not a dose the
    # quarantine asks for, or an older void).
    void_asks_again: Mapped[bool | None] = mapped_column(Boolean)
    # The first record's id of the submission this record was entered with
    # (record_health_event; the migration backfills only what it can prove).
    # The submission's expense is one ledger row (source_id = entry_id), so a
    # void can re-book exactly what the entry's live records still carry.
    entry_id: Mapped[int | None] = mapped_column(Integer)
    # medicine-register. The substances the goat was given (the reference's
    # codes, fixed at write time from the given registered products or the
    # recognised product text): every class reader reads this column, never
    # product_name. The hold the register's rule gave (withdrawal_rule_until,
    # on withdrawal_rule's basis) and withdrawal_until, which may be later, or
    # earlier only on withdrawal_authority (a vet's name and prescription).
    substances: Mapped[list[str]] = mapped_column(
        JSONB, default=default_record_substances, server_default=text("'[]'::jsonb")
    )
    withdrawal_rule_until: Mapped[dt.date | None] = mapped_column(Date)
    withdrawal_rule: Mapped[str | None] = mapped_column(String(16))
    withdrawal_authority: Mapped[str | None] = mapped_column(String(120))
    # A course recorded once, on its first day (2-30 days; NULL is one day).
    course_days: Mapped[int | None] = mapped_column(SmallInteger)
    # Toltrazuril's marked heap: the treated kids' dung kept apart to this day.
    manure_heap_until: Mapped[dt.date | None] = mapped_column(Date)
    # The medicine cautions acknowledged for this goat ('Given anyway'), and
    # PROHIBITED_GIVEN on a banned drug recorded as already given.
    medicine_cautions: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # quarantine-v2 round B, repair 5 (R8 (2), IR31): the quarantine drench's
    # drug groups this record did not give because a medicine caution told the
    # crew to leave the drug out, as the marks stood when the dose was saved
    # (services/drench_exclusions; NULL: nothing was judged). A later scan, a
    # cleared look or a corrected age never takes them back.
    withheld_classes: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    # The day the doses were given when later than the record's date (a pen
    # set saved under an earlier treatment's date); every medicine fact counts
    # from coalesce(dosed_on, date) + course_days - 1.
    dosed_on: Mapped[dt.date | None] = mapped_column(Date)
    # A treatment that gave no medicine (a wound cleaned): no hold.
    no_medicine_given: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # medicine-fu-01 (pa-22 parts 2-3). How the prescription of a row giving
    # an antibiotic, NSAID, tick fever medicine or refused drug stands
    # (PRESCRIBED, MISSING: already given without it, the vet reviews it,
    # SELLER: a seller's dose), the prescription's number or date (the vet is
    # vet_name), and a reserve antibiotic's justification (CULTURE: the lab's
    # result and reference; VET_REASON: the vet's written reason).
    prescription_ref: Mapped[str | None] = mapped_column(String(MAX_PRESCRIPTION_REF_LENGTH))
    reserve_justification_kind: Mapped[str | None] = mapped_column(String(12))
    reserve_justification: Mapped[str | None] = mapped_column(String(MAX_JUSTIFICATION_LENGTH))
    prescription_state: Mapped[str | None] = mapped_column(
        String(12), default=default_prescription_state
    )
    # herd-round-deferrals-and-spacing: a vaccine dose given while the one
    # deferral rule left the goat out (a camp team's, the vet's order, a dose
    # given before the app deferred her: 'Vaccinated anyway'), and the
    # reasons it overrode, in the rule's order (services/vaccine_deferrals).
    deferral_reasons: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # quarantine-v2 (R9, Q18; pa-41 (6)): the seller gave this dose before
    # the farm bought the animal ('Given before this animal was bought'),
    # dated on or before her purchase date. It never counts toward a
    # quarantine protocol duty or a release floor. A seller's VACCINE row with
    # no certificate number and no 'card seen' tick (``seller_card_seen``)
    # is history only: it counts for no course, reach credit, booster, owed
    # dose or adult PPR dose (services/health.record_programme_names'
    # seller_unverified; counted_dose_clause). A seller's drench always
    # counts for the 21-day salicylanilide spacing.
    given_before_purchase: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    seller_card_seen: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )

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


def seller_unverified(
    *, given_before_purchase: bool, certificate_number: str | None, seller_card_seen: bool
) -> bool:
    """quarantine-v2 (R9 (3), pa-41 (6)): a seller's dose with neither a
    certificate number nor a 'card seen' tick, kept as history only. The
    record_programme_names keyword every dose reader passes; its SQL twin is
    counted_dose_clause."""
    return given_before_purchase and not (certificate_number or "").strip() and not seller_card_seen


def counted_dose_clause(event: Any = HealthEvent) -> ColumnElement[bool]:
    """``event`` counts as a dose (quarantine-v2, R9 (3)): not a seller's
    VACCINE record kept as history only (seller_unverified). The SQL twin
    for the dose readers that join the schedule template directly."""
    from sqlalchemy import func, or_

    clause: ColumnElement[bool] = or_(
        event.given_before_purchase.is_(False),
        event.type != HealthEventType.VACCINE.value,
        event.seller_card_seen.is_(True),
        func.btrim(func.coalesce(event.certificate_number, "")) != "",
    )
    return clause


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


# herd-vaccines-01-cadence (migration c9e1a3b5d7f0): the longest seeded or
# hand-edited timing note a vaccine template holds.
TIMING_NOTE_MAX_LENGTH = 500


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
    # herd-vaccines-01-cadence: 500 characters (TIMING_NOTE_MAX_LENGTH), so a
    # note keeps its clinical content with the needle rule (pa-23 part 1).
    timing_note: Mapped[str | None] = mapped_column(String(TIMING_NOTE_MAX_LENGTH))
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
        CheckConstraint(
            f"exclusion_kind IN ({sql_in_values(ExclusionKind)})",
            name="ck_health_round_exclusions_kind",
        ),
    )

    task_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    animal_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    farm_id: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)
    recorded_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    recorded_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    # herd-round-deferrals-and-spacing (pa-23 part 4): OTHER (the default:
    # not found, tag unreadable, any reason-only exclusion) on a vaccine round
    # is owed at the next 1st or 15th session; NOT_ELIGIBLE and NO_DOSE_OWED
    # (the owner's) end that dose; LEFT_THE_HERD is the departure writers'.
    exclusion_kind: Mapped[str] = mapped_column(
        String(16), default=ExclusionKind.OTHER.value, server_default=text("'OTHER'")
    )


class VaccineFitnessMark(Base):
    """A crew's 'Not fit today' mark of one goat (herd-round-deferrals-and-spacing).

    Register Q17 decision 6: FAMACHA 4-5, bottle jaw, a body condition under
    2, a rectal temperature of 40.0 °C or more, or visibly ill. A live vaccine
    waits for any sign, a killed one for a fever or illness only
    (services/vaccine_deferrals FITNESS). Recorded on a vaccine duty (a herd
    round's target, a batch duty's animal, the goat of her own duty) or none.
    Append-only: a mark is voided once, never edited (migration
    d4f6a8c0e2b5's triggers); it leaves with its duty or its goat.
    """

    __tablename__ = "vaccine_fitness_marks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["farm_id", "task_id"],
            ["tasks.farm_id", "tasks.id"],
            name="fk_vaccine_fitness_marks_task",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_vaccine_fitness_marks_animal",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "jsonb_typeof(signs) = 'array' AND jsonb_array_length(signs) > 0 AND "
            f"signs <@ '{json_array_literal(tuple(sign.value for sign in FitnessSign))}'::jsonb",
            name="ck_vaccine_fitness_marks_signs",
        ),
        CheckConstraint(
            "temperature_c IS NULL OR (temperature_c >= 30.0 AND temperature_c <= 45.0)",
            name="ck_vaccine_fitness_marks_temperature",
        ),
        CheckConstraint(
            "temperature_c IS NULL OR ((temperature_c >= 40.0) = (signs ? 'FEVER'))",
            name="ck_vaccine_fitness_marks_fever",
        ),
        CheckConstraint("note IS NULL OR btrim(note) <> ''", name="ck_vaccine_fitness_marks_note"),
        CheckConstraint(
            "(voided_at IS NULL AND voided_by_id IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND voided_by_id IS NOT NULL AND void_reason IS NOT NULL "
            "AND btrim(void_reason) <> '')",
            name="ck_vaccine_fitness_marks_void_state",
        ),
        Index("ix_vaccine_fitness_marks_farm_animal_day", "farm_id", "animal_id", "marked_on"),
        Index("ix_vaccine_fitness_marks_farm_task", "farm_id", "task_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    task_id: Mapped[int | None] = mapped_column(Integer)
    animal_id: Mapped[int] = mapped_column(Integer)
    marked_on: Mapped[dt.date] = mapped_column(Date)
    signs: Mapped[list[str]] = mapped_column(JSONB)
    temperature_c: Mapped[Decimal | None] = mapped_column(Numeric(3, 1))
    note: Mapped[str | None] = mapped_column(Text)
    recorded_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    recorded_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    voided_at: Mapped[datetime | None]
    voided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    void_reason: Mapped[str | None] = mapped_column(String(255))


class VaccineDeferral(Base):
    """One (vaccine list, goat, vaccine) the one deferral rule deferred
    (herd-round-deferrals-and-spacing).

    Written by the rule, never by a person (no author): a herd round's
    snapshot, addition, release join and refresh, a fitness mark on a round
    or batch duty, and the batch duty's record for the goats it left out.
    The row settles the round's unit for completion; its dose is owed from
    ``give_from`` (None: when the reason ends) and asked at the farm's owed
    dose sessions (services/health_rounds.owed_doses). Append-only; it leaves
    with its list.
    """

    __tablename__ = "vaccine_deferrals"
    __table_args__ = (
        UniqueConstraint(
            "farm_id", "task_id", "animal_id", "programme", name="uq_vaccine_deferrals_unit"
        ),
        ForeignKeyConstraint(
            ["farm_id", "task_id"],
            ["tasks.farm_id", "tasks.id"],
            name="fk_vaccine_deferrals_task",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["farm_id", "round_task_id", "animal_id"],
            [
                "health_round_targets.farm_id",
                "health_round_targets.task_id",
                "health_round_targets.animal_id",
            ],
            name="fk_vaccine_deferrals_round_target",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_vaccine_deferrals_animal",
            ondelete="CASCADE",
        ),
        CheckConstraint("btrim(programme) <> ''", name="ck_vaccine_deferrals_programme"),
        CheckConstraint(
            f"reason IN ({sql_in_values(DeferralReason)})", name="ck_vaccine_deferrals_reason"
        ),
        CheckConstraint(
            "give_from IS NULL OR give_from > deferred_on", name="ck_vaccine_deferrals_give_from"
        ),
        CheckConstraint(
            "round_task_id IS NULL OR round_task_id = task_id",
            name="ck_vaccine_deferrals_round_task",
        ),
        CheckConstraint("jsonb_typeof(detail) = 'object'", name="ck_vaccine_deferrals_detail"),
        Index(
            "ix_vaccine_deferrals_farm_animal_programme",
            "farm_id",
            "animal_id",
            "programme",
            "deferred_on",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    task_id: Mapped[int] = mapped_column(Integer)
    round_task_id: Mapped[int | None] = mapped_column(Integer)
    animal_id: Mapped[int] = mapped_column(Integer)
    programme: Mapped[str] = mapped_column(String(120))
    reason: Mapped[str] = mapped_column(String(32))
    deferred_on: Mapped[dt.date] = mapped_column(Date)
    give_from: Mapped[dt.date | None] = mapped_column(Date)
    give_from_estimated: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    recorded_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
