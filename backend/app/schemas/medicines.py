"""Pydantic schemas for the medicine register (medicine-register).

The register's values (models/medicine_reference.py) and the farm's
registered products (GET/POST /api/health/medicines), and the medicine check
a record runs before anyone doses (POST /api/health/events/medicine-check).
"""

import datetime as dt
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..models.medicine_reference import (
    MAX_COURSE_DAYS,
    MAX_LABEL_WITHDRAWAL_DAYS,
    MAX_PRODUCT_INGREDIENTS,
    MAX_PRODUCTS_PER_RECORD,
)
from ..models.medicines import MAX_PRODUCT_PROGRAMMES
from .animals import BucketStr
from .common import BoundedId, PostgresText, StrictBool, StrictInputModel, StrictInt
from .health import (
    MAX_BULK_HEALTH_TARGETS,
    MAX_OMITTED_PRODUCTS,
    AdministrationRouteStr,
    HealthEventTypeStr,
    OmittedProductIn,
    SubstanceCode,
)
from .tick_checks import TickCheckAskOut, TickDrugOut

MedicineKindStr = Literal["MEDICINE", "VACCINE"]
WithdrawalRuleStr = Literal[
    "LABEL", "TABLE", "OFF_LABEL", "DEFAULT", "UNREGISTERED", "UNNAMED", "PROHIBITED_GIVEN"
]
RoutinePairStr = Literal["SALE_STOCK_OR_KID", "OTHER"]
# A strength is mg of the active ingredient per ml of the product (a label's
# % w/v times 10); the register refuses one the composition (or, stating none,
# the name) contradicts (services/medicines.create_medicine_product).
StrengthMgPerMl = Annotated[float, Field(gt=0, le=1000, allow_inf_nan=False)]
LabelDays = Annotated[StrictInt, Field(ge=0, le=MAX_LABEL_WITHDRAWAL_DAYS)]
ProgrammeName = Annotated[PostgresText, Field(min_length=1, max_length=120)]


class MedicineIngredientIn(StrictInputModel):
    """One ticked active ingredient and its strength in mg per ml: a label's
    % w/v times 10 ("Levamisole HCl 3% w/v" is 30). A strength that agrees
    with none of the figures the composition (or, stating none, the name)
    states for the ingredient is refused (422 STRENGTH_MISMATCH)."""

    substance: SubstanceCode
    mg_per_ml: StrengthMgPerMl | None = None


class MedicineProductIn(StrictInputModel):
    """POST /api/health/medicines: one product, from its pack's label.

    A MEDICINE needs how it is given (route) and the label's composition
    line, and ticks each active ingredient the reference knows (the name and
    composition are read: a recognised ingredient left unticked is refused,
    and a banned one is refused for every kind). A VACCINE names the
    programmes it protects against (0-3 seeded vaccine programmes) and ticks
    no ingredient. ``label_goat_meat_days`` 0 means the label says nil for
    goats and needs ``label_goat_nil_confirmed``; empty, the label states
    none for goats. ``label_longest_meat_days`` is the label's longest meat
    withdrawal for any species (the off-label term when goats have none)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: PostgresText = Field(min_length=1, max_length=120)
    kind: MedicineKindStr
    route: AdministrationRouteStr | None = None
    composition: PostgresText | None = Field(default=None, max_length=255)
    ingredients: list[MedicineIngredientIn] = Field(
        default_factory=list, max_length=MAX_PRODUCT_INGREDIENTS
    )
    label_goat_meat_days: LabelDays | None = None
    label_goat_nil_confirmed: StrictBool = False
    label_longest_meat_days: LabelDays | None = None
    programmes: list[ProgrammeName] = Field(default_factory=list, max_length=MAX_PRODUCT_PROGRAMMES)
    notes: PostgresText | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _label(self) -> "MedicineProductIn":
        codes = [item.substance for item in self.ingredients]
        if len(set(codes)) != len(codes):
            raise ValueError("An ingredient is ticked twice")
        if len(set(self.programmes)) != len(self.programmes):
            raise ValueError("A programme is named twice")
        if (
            self.label_goat_meat_days is not None
            and self.label_longest_meat_days is not None
            and self.label_longest_meat_days < self.label_goat_meat_days
        ):
            raise ValueError("The label's longest meat withdrawal is at least its goat value")
        if self.kind == "MEDICINE":
            if self.route is None or not self.composition:
                raise ValueError("A medicine needs its route and the label's composition line")
            if self.programmes:
                raise ValueError("Only a vaccine names the programmes it protects against")
        elif self.ingredients:
            raise ValueError("A vaccine is registered without active ingredients")
        return self


class MedicineArchiveIn(StrictInputModel):
    """POST /api/health/medicines/{id}/archive carries no body; the
    idempotent replay keys on the path."""


class MedicineIngredientOut(BaseModel):
    substance: str
    mg_per_ml: float | None = None


class MedicineHoldOut(BaseModel):
    """The hold a record linking the product gets, per course day 1: W days
    on ``rule``'s basis (None: no hold, a vaccine with a nil label)."""

    days: int
    rule: WithdrawalRuleStr
    source_substance: str | None = None


class MedicineProductOut(BaseModel):
    id: int
    name: str
    kind: MedicineKindStr
    route: AdministrationRouteStr | None = None
    composition: str | None = None
    ingredients: list[MedicineIngredientOut] = []
    label_goat_meat_days: int | None = None
    label_longest_meat_days: int | None = None
    programmes: list[str] = []
    notes: str | None = None
    archived: bool = False
    substances: list[str] = []
    classes: list[str] = []
    hold: MedicineHoldOut | None = None
    # The label holds some species longer than the goat rule's hold: ask the
    # vet whether goats need longer (a long-acting formulation).
    label_longest_exceeds_hold: bool = False


class MedicineSubstanceOut(BaseModel):
    """One substance of the reference: its classes, goat-table withdrawals
    (by route class, None for any form), goat dose by mouth and how it is
    weighed (BAND, OWN_NEVER_ABOVE, OWN). medicine-fu-01: an antibiotic's
    EMA AMEG category (``importance``), whether a record giving it needs the
    vet's prescription (``prescription``), and its goat withdrawal floors by
    route class (``floor_days``, ANY for any form)."""

    code: str
    classes: list[str]
    prohibited: bool
    withdrawal_days: dict[str, int] = {}
    dose_mg_per_kg: float | None = None
    weighed_by: Literal["BAND", "OWN_NEVER_ABOVE", "OWN"] | None = None
    importance: Literal["A", "B", "C", "D"] | None = None
    prescription: bool = False
    floor_days: dict[str, int] = {}


class MedicineRulesOut(BaseModel):
    """The rule constants the Medicines page states."""

    default_withdrawal_days: int
    off_label_factor: float
    unregistered_min_withdrawal_days: int
    anti_coccidial_unknown_hold_days: int
    prohibited_given_hold_days: int
    fmd_blemish_caution_days: int
    salicylanilide_repeat_min_days: int
    closantel_max_doses_per_year: int
    no_albendazole_females_from_months: int
    no_levamisole_from_gestation_day: int
    toltrazuril_manure_separate_days: int
    toltrazuril_manure_same_plot_years: int
    drench_weight_band_kg: int
    test_dip_min_goats: int
    test_dip_max_goats: int
    young_kid_own_weight_max_age_months: int
    max_course_days: int
    max_products_per_record: int


class MedicinePairRefOut(BaseModel):
    pair: RoutinePairStr
    substances: list[str]


class MedicineRegisterOut(BaseModel):
    """GET /api/health/medicines: the farm's products and the reference."""

    products: list[MedicineProductOut]
    substances: list[MedicineSubstanceOut]
    rules: MedicineRulesOut
    pairs: list[MedicinePairRefOut]
    scours_pair_alternatives: list[str]
    # medicine-fu-01: the farm's tick drug and the failures that set it.
    tick_drug: TickDrugOut | None = None


# ---------------------------------------------------------------------------
# The medicine check
# ---------------------------------------------------------------------------
class MedicineCheckIn(StrictInputModel):
    """POST /api/health/events/medicine-check (health.manage): what the
    record route would apply to these animals, before anyone doses. The same
    inputs as the write; ``animal_ids`` are the goat (one) or the reviewed
    set (a pen or batch), filtered to this farm's ACTIVE animals. A future
    date answers applies=false."""

    model_config = ConfigDict(str_strip_whitespace=True)

    type: HealthEventTypeStr
    date: dt.date | None = None
    dosed_on: dt.date | None = None
    scope: Literal["animal", "bucket", "batch"] = "animal"
    animal_ids: list[BoundedId] = Field(default_factory=list, max_length=MAX_BULK_HEALTH_TARGETS)
    product_ids: list[BoundedId] | None = Field(
        default=None, min_length=1, max_length=MAX_PRODUCTS_PER_RECORD
    )
    product_name: PostgresText | None = Field(default=None, max_length=120)
    disease_target: PostgresText | None = Field(default=None, max_length=120)
    route: AdministrationRouteStr | None = None
    course_days: Annotated[StrictInt, Field(ge=1, le=MAX_COURSE_DAYS)] | None = None
    withdrawal_until: dt.date | None = None
    schedule_template_name: PostgresText | None = Field(default=None, max_length=120)
    task_id: BoundedId | None = None
    given_before_purchase: StrictBool = False
    prohibited_already_given: StrictBool = False
    no_medicine_given: StrictBool = False
    omitted_products: list[OmittedProductIn] | None = Field(
        default=None, min_length=1, max_length=MAX_OMITTED_PRODUCTS
    )
    alternatives_given: list[SubstanceCode] | None = Field(default=None, min_length=1, max_length=8)
    # medicine-fu-01: the pen or batch of a bucket or batch check, so the tick
    # question knows a check that already stands for this treatment (an older
    # client sends neither: the question is then asked without that dedupe).
    bucket: BucketStr | None = None
    purchase_batch_id: BoundedId | None = None

    @model_validator(mode="after")
    def _shape(self) -> "MedicineCheckIn":
        if self.product_ids is not None and len(set(self.product_ids)) != len(self.product_ids):
            raise ValueError("product_ids names a medicine twice")
        if self.product_ids is not None and self.product_name:
            raise ValueError("Send product_ids or product_name, not both")
        # The check refuses a dose day wherever the write (HealthEventIn)
        # does, in the same words (I24).
        if self.dosed_on is not None:
            if self.type in ("EXAM", "FECAL_EXAM"):
                raise ValueError("dosed_on does not apply to an exam")
            if self.given_before_purchase or self.prohibited_already_given:
                raise ValueError(
                    "dosed_on does not apply to a seller's dose or a banned drug already given"
                )
        return self


class MedicineProductRefOut(BaseModel):
    id: int
    name: str
    kind: MedicineKindStr
    route: AdministrationRouteStr | None = None


class MedicineWithdrawalOut(BaseModel):
    days: int
    rule: WithdrawalRuleStr
    until: dt.date | None = None
    course_days: int
    source_substance: str | None = None
    source_product_id: int | None = None


class MedicineRowHoldOut(BaseModel):
    """A goat whose hold differs from the record's (she was left out of a
    product)."""

    animal_id: int
    until: dt.date | None = None
    rule: WithdrawalRuleStr | None = None
    substances: list[str] = []


class MedicinePairOut(BaseModel):
    pair: RoutinePairStr
    substances: list[str]
    animal_ids: list[int]


class MedicineNoteOut(BaseModel):
    """Information only (SALE_STOCK_PAIR, SINGLE_DRENCH_GROUP; quarantine-v2:
    LEFT_OUT, a goat somebody left out of the treatment this record gives, with
    ``params`` tag, reason, on and again_on): never stored, never a refusal."""

    kind: str
    animal_id: int | None = None
    params: dict[str, str | int] = {}


class MedicineCautionOut(BaseModel):
    """A caution the write refuses (409 MEDICINE_CAUTION) unless the drug is
    left out for the goat, the goat is left out, or it is acknowledged
    ({kind, animal_id}). ``animal_id`` None: a product caution."""

    kind: str
    animal_id: int | None = None
    animal_tag: str | None = None
    requires_ack: bool = True
    params: dict[str, str | int] = {}


class MedicineDoseOut(BaseModel):
    """One goat's dose of one product. ``note``: WEIGH_FIRST, BY_LABEL,
    NO_STRENGTH (mg only), NO_ALBENDAZOLE, FROM_LIST, DOUBLE_DOSE (no dose:
    another product picked for the goat already gives this drug),
    GIVEN_EARLIER (no dose: another record already gave her this drug on
    this dose day)."""

    animal_id: int
    product_id: int | None = None
    substance: str | None = None
    weight_kg: float | None = None
    weight_date: dt.date | None = None
    # quarantine-v2 round B, repair 1 (IR11): where the weight came from:
    # ARRIVAL_CHECK, WEIGHED, BATCH_ESTIMATE or ENTRY (null: no weight).
    weight_source: str | None = None
    band_kg: float | None = None
    mg: float | None = None
    ml: float | None = None
    own_weight: bool = False
    dilute: bool = False
    note: str | None = None


class PrescriptionAskOut(BaseModel):
    """What the record's paperwork needs (medicine-fu-01; the write applies
    the same rule): the paperwork substances given (an antibiotic, an NSAID,
    a tick fever medicine, a refused drug already given), the reserve (AMEG
    category B) antibiotics among them, the record's most restrictive AMEG
    category, and whether only a culture result will do for a reserve drug
    (``culture_reason`` CATEGORY_A: a third- or fourth-generation
    cephalosporin with a beta-lactamase inhibitor; BAKRID_LOT: a male of a
    Bakrid's lot within 42 days of it)."""

    substances: list[str]
    reserve: list[str] = []
    category: Literal["A", "B", "C", "D"] | None = None
    culture_only: bool = False
    culture_reason: Literal["CATEGORY_A", "BAKRID_LOT"] | None = None


class MedicineCheckOut(BaseModel):
    """What the record would apply (POST /api/health/events/medicine-check).

    ``applies`` false: nothing to check (no animals, a future date). The hold
    (``withdrawal``: the rule for the first goat's row, ``effective_until``
    the date the write stores, ``below_rule`` when a typed date is earlier
    than the rule), the goats whose hold differs (``rows``), the cautions,
    information notes, doses, routine pairs by goat, the toltrazuril manure
    heap, whether an acaricide is named (``acaricide``; ``test_dip`` for a
    pen or batch) and, for an FMD vaccine, the 60-day carcass-blemish
    caution's last day. ``dose_day_matters``: the record is dated before
    today and a medicine fact counts from its dose day."""

    applies: bool
    dose_day_matters: bool = False
    registered: bool = False
    product_name: str | None = None
    products: list[MedicineProductRefOut] = []
    archived_matches: list[MedicineProductRefOut] = []
    substances: list[str] = []
    prohibited: list[str] = []
    alternatives: list[list[str]] = []
    withdrawal: MedicineWithdrawalOut | None = None
    effective_until: dt.date | None = None
    below_rule: bool = False
    rows: list[MedicineRowHoldOut] = []
    manure_heap_until: dt.date | None = None
    anti_coccidial_unknown: bool = False
    acaricide: bool = False
    test_dip: bool = False
    fmd_blemish_caution_until: dt.date | None = None
    pairs: list[MedicinePairOut] = []
    notes: list[MedicineNoteOut] = []
    cautions: list[MedicineCautionOut] = []
    doses: list[MedicineDoseOut] = []
    # medicine-fu-01: the paperwork the record needs (None: none, or a
    # seller's dose), the tick question of a pen's or batch's acaricide
    # treatment (None: not one), and the farm's tick drug when an acaricide
    # is named.
    prescription: PrescriptionAskOut | None = None
    tick_check: TickCheckAskOut | None = None
    tick_drug: TickDrugOut | None = None
