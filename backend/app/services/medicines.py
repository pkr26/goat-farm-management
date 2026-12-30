"""The medicine register's database-facing rules (medicine-register).

One service owns every rule the record route, the medicine check and the
Medicines page apply (register CAL-BAKRID B-D, CAL-DEWORMING, LITTER-CHECKS,
Q18, H07-VALUES, CAL-ECTOPARASITE, Q14, CAL-FMD), so the three cannot
disagree:

* resolve_record_medicines: which registered products a record links (by id
  or by a typed name), its canonical product name, the refused drugs, the
  free-text alternatives, what a programme record must give (a dewormer, the
  anti-coccidial drench's coccidiostat), the goats left out of one medicine
  (never of a vaccine), a registered vaccine's programmes filling a blank
  target, and each row's substances; vaccine_credit_refusal: a vaccination
  counts only for what its registered vaccines protect against, and is never
  a treatment programme's dose;
* row_facts and apply_typed_withdrawal: each row's meat withdrawal by the
  reference's rule (models/medicine_reference.py), counted from the last dose
  day, raised freely by a typed date and lowered only on a vet's authority;
* medicine_cautions: the cautions each row's given substances raise for its
  goat (salicylanilide spacing, the closantel limit, albendazole for females,
  levamisole late in pregnancy or with an organophosphate, non-pyrethroid
  acaricides, one drug given twice) on every dose day of its course, its
  doses counted per source (each product given, or each part of the text:
  two holding one drug are two doses of it), and the Bakrid lot's
  withdrawal for any row whose hold, from whatever source, takes a male out
  of a Bakrid's lot (judged from the first dose day against every Bakrid the
  hold reaches), each resolved by
  leaving the drug out for that goat, leaving the goat out, or an exact
  acknowledgement;
* the check's doses, routine pairs and information notes; the FMD carcass
  blemish caution at a sale; the product register.

Every statement reading health_events applies live_health_event (hfu-09): a
voided record never holds, cautions, counts toward a limit or a spacing,
removes a male from the Bakrid lot or shows an FMD caution.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import String, and_, func, literal, select
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Animal,
    AnimalStatus,
    Bucket,
    Farm,
    HealthEvent,
    HealthEventProduct,
    HealthEventType,
    KiddingRecord,
    KidEntry,
    MedicineProduct,
    MedicineProductSubstance,
    Task,
    TaskCategory,
    TaskStatus,
    User,
    VaccineTemplate,
    WeightRecord,
    live_health_event,
)
from ..models import medicine_reference as ref
from ..schemas.common import (
    MEDICINE_ALTERNATIVES_REASON,
    MEDICINE_CAUTION_REASON,
    MEDICINE_CONTENTS_MISMATCH_REASON,
    PRESCRIPTION_REQUIRED_REASON,
    PROHIBITED_MEDICINE_REASON,
    STRENGTH_MISMATCH_REASON,
    WITHDRAWAL_BELOW_RULE_REASON,
    ReasonedHTTPException,
    lifecycle_conflict,
    standing_quota,
)
from ..utils import add_months, utcnow
from ._common import _add_task
from .bakrid_guard import (
    bakrid_catch_up_day,
    guarded_bakrid,
    qurbani_cohort,
    withdrawal_runs_into_bakrid,
)
from .breeding import arrival_late_pregnant_looks, gestation_days_on, open_pregnancy_days
from .health import (
    PRE_KIDDING_COUNTS_AS,
    PRE_KIDDING_ET_TEMPLATE,
    ProgrammeSpec,
    record_programme_names,
)
from .tick_checks import TickFailure, farm_tick_failures, fit_tags

# ---------------------------------------------------------------------------
# Refusals (byte-pinned: lib/server-error-phrases.ts maps the reasons first)
# ---------------------------------------------------------------------------
PROHIBITED_MEDICINE_DETAIL = (
    "This medicine contains a drug banned for food animals ({names}): do not give it. "
    "If it was already given, record it with prohibited_already_given"
)
WITHDRAWAL_BELOW_RULE_DETAIL = (
    "The meat withdrawal date is before the medicine's rule ({until}): "
    "a shorter withdrawal needs the vet's authority (withdrawal_authority)"
)
MEDICINE_CAUTION_DETAIL = (
    "Medicine cautions for: {animals}. Leave the medicine out for these animals, leave them "
    "out of the record, or confirm each one (medicine_cautions_acknowledged)"
)
MEDICINE_CONTENTS_MISMATCH_DETAIL = (
    "The name or composition names {names}: tick it as an active ingredient"
)
# round-4 repair: a strength the label's own figure contradicts (a percentage
# typed as mg per ml would show ten times the dose).
STRENGTH_MISMATCH_DETAIL = (
    "The strength entered for {substance} ({typed} mg per ml) is not the label's ({stated}): "
    "enter the strength in mg per ml (1% w/v is 10 mg per ml)"
)
# round-5 audit (the round-4 class): a bolus's, tablet's or powder's label
# states mg per unit or per gram, never mg per ml.
SOLID_STRENGTH_DETAIL = (
    "A bolus, tablet, capsule, powder, granules or paste has no strength in mg per ml: "
    "leave the strength empty (each goat's dose then shows in mg)"
)
MEDICINE_ALTERNATIVES_DETAIL = (
    "The product names alternatives ({groups}): say which was given (alternatives_given)"
)
PROHIBITED_FLAG_DETAIL = (
    "prohibited_already_given applies only to a record naming a drug banned for food animals"
)
PROHIBITED_HOLD_DETAIL = (
    "A banned drug already given holds the animal from sale for 730 days; "
    "leave withdrawal_until empty"
)
DUPLICATE_PRODUCT_DETAIL = "An active medicine with this name is already on the farm's list"
PRODUCT_ARCHIVED_DETAIL = "This medicine is already archived"
PRODUCTS_FULL_DETAIL = (
    f"The farm's medicine list holds at most {ref.MAX_PRODUCTS_PER_FARM} active medicines; "
    "archive one first"
)
UNKNOWN_PRODUCT_DETAIL = "A chosen medicine is not on this farm's active list"
PRODUCT_KIND_DETAIL = (
    "A vaccine record takes vaccines from the list, and a treatment, deworming or vitamin "
    "record takes medicines"
)
PRODUCT_TYPE_DETAIL = (
    "Registered medicines are recorded on treatment, deworming, vitamin or vaccine records"
)
OMISSION_DETAIL = (
    "omitted_products must name animals and medicines of this record, and leave each animal "
    "at least one medicine (leave an animal that got none out of the record)"
)
NO_MEDICINE_DETAIL = (
    "no_medicine_given applies only to a treatment that names no medicine and no withdrawal"
)
# repair (round 1): the programme rule, the vaccine record's credit and the
# omissions it allows (I18, I19, I28, I29).
OMISSION_VACCINE_DETAIL = (
    "omitted_products does not apply to a vaccine record: record each vaccine on its own "
    "record, leaving out the animals that did not get it"
)
OMISSION_PROGRAMME_DETAIL = (
    "omitted_products must leave each animal a medicine that gives the record's programme "
    "(a dewormer on a deworming record, a coccidiostat on the anti-coccidial drench)"
)
PROGRAMME_DEWORMER_DETAIL = (
    "A deworming record must give a dewormer, and none of the medicines it names is one: "
    "record any other medicine as a treatment or a vitamin"
)
PROGRAMME_SELLER_DETAIL = (
    "A seller's dose recorded as deworming must be a dewormer: record any other medicine on "
    "the seller's card as a treatment dated the purchase day"
)
PROGRAMME_COCCIDIOSTAT_DETAIL = (
    "The anti-coccidial drench must give a coccidiostat, and none of the medicines it names is "
    "one: record any other medicine as a treatment with no programme"
)
NO_MEDICINE_PROGRAMME_DETAIL = (
    "no_medicine_given does not apply to a treatment filed under a programme or to a "
    "coccidiosis treatment: name the medicine, or leave it unnamed"
)
VACCINE_TREATMENT_PROGRAMME_DETAIL = (
    "A vaccine record cannot be a dose of a treatment programme (the anti-coccidial drench): "
    "record the medicine as a treatment"
)
VACCINE_PROGRAMME_DETAIL = (
    "The vaccines chosen are not registered for every programme this record counts for: "
    "choose the vaccine for that disease, or correct the disease target"
)
COURSE_TYPE_DETAIL = "course_days applies only to treatment, deworming and vitamin records"
NIL_LABEL_DETAIL = (
    "A goat meat withdrawal of 0 needs label_goat_nil_confirmed: the label must say nil for goats"
)
PROGRAMMES_DETAIL = "A vaccine's programmes must be the farm's vaccine programmes"
MEDICINE_INGREDIENTS_DETAIL = (
    "A medicine is registered with its route and composition; a vaccine with neither "
    "ingredients nor strengths"
)
# medicine-fu-01 (pa-22 parts 2-3): the prescription rule's refusals.
PRESCRIPTION_REQUIRED_DETAIL = (
    "A record giving {names} needs the prescribing vet (vet_name), the prescription's number "
    "or date (prescription_ref) and, for a reserve antibiotic, a culture result or the vet's "
    "written reason (reserve_justification): if it was already given without them, send "
    "prescription_missing"
)
PRESCRIPTION_MISSING_FLAG_DETAIL = (
    "prescription_missing applies only to a record giving an antibiotic, NSAID or tick fever "
    "medicine whose prescription is not recorded"
)
PRESCRIPTION_REVIEW_KEY = "prescription_review"
# The tags a prescription review duty's args list (the rest are 'more').
PRESCRIPTION_REVIEW_TAGS = 10

# The anti-coccidial programme (health-07: a TREATMENT programme). The words
# that make any other treatment a coccidiosis treatment are the reference's
# (medicine_reference.coccidiosis_target).
ANTI_COCCIDIAL_TEMPLATE = "Anti-coccidial drench"


# ---------------------------------------------------------------------------
# Products
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ProductFacts:
    """A registered product as the rules read it."""

    id: int
    name: str
    kind: str
    route: str | None
    composition: str | None
    ingredients: tuple[tuple[str, Decimal | None], ...]
    label_goat_meat_days: int | None
    label_longest_meat_days: int | None
    programmes: tuple[str, ...]
    notes: str | None
    archived: bool

    @property
    def substances(self) -> tuple[str, ...]:
        return ref.ordered(code for code, _strength in self.ingredients)

    def strength(self, substance: str) -> Decimal | None:
        return next((mg for code, mg in self.ingredients if code == substance), None)

    def withdrawal(self) -> ref.Withdrawal | None:
        return ref.product_withdrawal(
            kind=self.kind,
            route=self.route,
            substances=self.substances,
            label_goat_days=self.label_goat_meat_days,
            label_longest_days=self.label_longest_meat_days,
            product_id=self.id,
        )

    def given_by_another_route(self, route: str | None) -> bool:
        """A medicine recorded as given by a route of another class than the
        one it is registered with (ref.route_class): an oral drench recorded
        as injected, an injection recorded as given by mouth."""
        return (
            self.kind == "MEDICINE"
            and bool(route)
            and ref.route_class(route) != ref.route_class(self.route)
        )

    def withdrawal_given_by(self, route: str | None) -> ref.Withdrawal | None:
        """The hold of this medicine given by ``route`` when that is another
        route class than its registered one (round-5 audit: withdrawal for
        every route), else None. Its label's goat value is the registered
        route's, so the dose is off-label: the goat table's value for the
        route given (or each ingredient's longest), and the off-label term
        (max(28, ceil(1.5 x the label's longest meat value, its goat value
        included)), 28 when it states none) wherever the table has no value
        for that route. The row holds for the longer of this and its own
        hold: a route recorded on the record never shortens a hold."""
        if not self.given_by_another_route(route):
            return None
        stated = [
            days
            for days in (self.label_goat_meat_days, self.label_longest_meat_days)
            if days is not None
        ]
        return ref.product_withdrawal(
            kind=self.kind,
            route=route,
            substances=self.substances,
            label_goat_days=None,
            label_longest_days=max(stated) if stated else None,
            product_id=self.id,
        )


def _name_key(value: Any) -> Any:
    """NAME_KEY_SQL of a SQL value (the stored key's own expression)."""
    return func.lower(func.regexp_replace(func.btrim(value), "[[:space:]]+", " ", "g"))


async def _product_facts(db: AsyncSession, farm_id: int, condition: Any) -> list[ProductFacts]:
    """Products of this farm matching ``condition``, each with its
    ingredients (two statements)."""
    products = list(
        (
            await db.execute(
                select(MedicineProduct)
                .where(MedicineProduct.farm_id == farm_id, condition)
                .order_by(MedicineProduct.id)
            )
        ).scalars()
    )
    if not products:
        return []
    ingredients: dict[int, list[tuple[str, Decimal | None]]] = {}
    for product_id, substance, mg in (
        await db.execute(
            select(
                MedicineProductSubstance.product_id,
                MedicineProductSubstance.substance,
                MedicineProductSubstance.mg_per_ml,
            ).where(
                MedicineProductSubstance.farm_id == farm_id,
                MedicineProductSubstance.product_id.in_([product.id for product in products]),
            )
        )
    ).all():
        ingredients.setdefault(int(product_id), []).append((str(substance), mg))
    return [
        ProductFacts(
            id=product.id,
            name=product.name,
            kind=product.kind,
            route=product.route,
            composition=product.composition,
            ingredients=tuple(
                sorted(
                    ingredients.get(product.id, ()),
                    key=lambda item: ref.ALL_SUBSTANCES.index(item[0]),
                )
            ),
            label_goat_meat_days=product.label_goat_meat_days,
            label_longest_meat_days=product.label_longest_meat_days,
            programmes=tuple(product.programmes or ()),
            notes=product.notes,
            archived=product.archived_at is not None,
        )
        for product in products
    ]


def canonical_product_name(products: Sequence[ProductFacts]) -> str:
    """The products' names sorted by casefold, then id, joined with ' + ',
    cut to 120 characters: every row of a handling stores it, whatever order
    the products were picked in."""
    return " + ".join(product.name for product in canonical_order(products))[:120]


def canonical_order(products: Sequence[ProductFacts]) -> tuple[ProductFacts, ...]:
    return tuple(sorted(products, key=lambda product: (product.name.casefold(), product.id)))


def _product_kind_for(event_type: str) -> str | None:
    if event_type == ref.VACCINE_EVENT_TYPE:
        return "VACCINE"
    if event_type in ref.DOSING_EVENT_TYPES:
        return "MEDICINE"
    return None


# ---------------------------------------------------------------------------
# Resolution (before any write)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MedicineInputs:
    """The medicine fields of a record (HealthEventIn) or a check
    (MedicineCheckIn), stripped."""

    event_type: str
    scope: str
    product_ids: tuple[int, ...] = ()
    product_name: str = ""
    disease_target: str = ""
    route: str | None = None
    course_days: int | None = None
    withdrawal_until: date | None = None
    withdrawal_authority: str = ""
    prohibited_already_given: bool = False
    no_medicine_given: bool = False
    omitted_products: tuple[tuple[int, int], ...] = ()
    alternatives_given: tuple[str, ...] | None = None
    given_before_purchase: bool = False
    dosed_on: date | None = None
    # The record is linked to the anti-coccidial TREATMENT programme (its
    # canonical programme, services/health.canonical_treatment_programme).
    anti_coccidial_link: bool = False
    # The record is linked to a TREATMENT programme (any, the drench
    # included): never 'No medicine was given' (I19).
    treatment_programme_link: bool = False
    # The record's schedule name as stored (a canonical programme name, or
    # free text): a coccidiosis word in it makes a coccidiosis treatment.
    schedule_template_name: str = ""


@dataclass(frozen=True)
class ResolvedMedicines:
    """What a record's medicine fields resolve to, before any write."""

    inputs: MedicineInputs
    products: tuple[ProductFacts, ...] = ()
    archived_matches: tuple[ProductFacts, ...] = ()
    product_name: str = ""
    # Free text's substances (after alternatives), or an archived name's
    # (its products' ingredients and the text's); () when products link.
    text_substances: tuple[str, ...] = ()
    # The target's, when no product is named.
    target_substances: tuple[str, ...] = ()
    alternatives: tuple[tuple[str, ...], ...] = ()
    prohibited: tuple[str, ...] = ()
    disease_target: str = ""
    omitted: Mapping[int, frozenset[int]] = field(default_factory=dict)

    @property
    def named(self) -> bool:
        """The record names a product (registered, archived or typed)."""
        return bool(self.products) or bool(self.inputs.product_name)

    def given_products(self, animal_id: int | None) -> tuple[ProductFacts, ...]:
        left_out = self.omitted.get(animal_id, frozenset()) if animal_id is not None else ()
        return tuple(product for product in self.products if product.id not in left_out)

    def row_substances(self, animal_id: int | None) -> tuple[str, ...]:
        """The substances this goat's row stores (I3)."""
        event_type = self.inputs.event_type
        if event_type in ref.NO_DOSE_EVENT_TYPES:
            return ()
        if self.inputs.prohibited_already_given:
            return ref.ordered((*self.text_substances, *self.target_substances))
        if event_type == ref.VACCINE_EVENT_TYPE:
            return ()
        if self.products:
            return ref.ordered(
                code for product in self.given_products(animal_id) for code in product.substances
            )
        if event_type in ref.RECOGNISED_ONLY_EVENT_TYPES:
            return self.text_substances
        return ref.ordered((*self.text_substances, *self.target_substances))

    def row_sources(self, animal_id: int | None) -> tuple[tuple[str, ...], ...]:
        """The doses this goat's row gives, one per source, each the
        substances it holds (round-5 repair: a goat's doses are counted per
        source, never as a set of substances): each registered product she
        was given; with none picked, an archived name as one source, else
        each part of the free text (its alternatives as answered, every
        member while unanswered), else, on a dosing record naming nothing,
        each part of the target. A source holding nothing the reference
        knows is left out. A vaccine and an exam give none; a banned drug
        already given is one source (its cautions are exempt)."""
        event_type = self.inputs.event_type
        if event_type in ref.NO_DOSE_EVENT_TYPES or event_type == ref.VACCINE_EVENT_TYPE:
            return ()
        if self.inputs.prohibited_already_given:
            given = self.row_substances(animal_id)
            return (given,) if given else ()
        if self.products:
            return tuple(
                product.substances
                for product in self.given_products(animal_id)
                if product.substances
            )
        if self.archived_matches:
            return (self.text_substances,) if self.text_substances else ()
        if self.inputs.product_name:
            if event_type not in ref.SUBSTANCE_EVENT_TYPES:
                return ()
            parts = ref.text_part_substances(
                self.inputs.product_name, self.inputs.alternatives_given
            )
        elif event_type in ref.DOSING_EVENT_TYPES:
            parts = ref.text_part_substances(self.inputs.disease_target, None)
        else:
            return ()
        return tuple(part for part in parts if part)


def _unprocessable(detail: str) -> ReasonedHTTPException:
    return ReasonedHTTPException(422, detail=detail)


def prohibited_refusal(substances: Sequence[str]) -> ReasonedHTTPException:
    names = ", ".join(substances)
    return ReasonedHTTPException(
        422,
        detail=PROHIBITED_MEDICINE_DETAIL.format(names=names),
        reason=PROHIBITED_MEDICINE_REASON,
        params={"substances": list(substances)},
    )


def vaccine_credit_refusal(
    products: Sequence[ProductFacts],
    credited: Iterable[str],
    programmes: Sequence[ProgrammeSpec],
) -> ReasonedHTTPException | None:
    """The refusal of a new vaccination credited (record_programme_names
    over its final link, schedule name, product name and target, and the
    vaccines it confirms) for what its vaccines cannot give, or None.

    I28: a vaccination is never a dose of a TREATMENT programme (the
    anti-coccidial drench). I29: when every vaccine it links declares its
    programmes, it counts only for those: the pre-kidding ET + TT course
    covers ET and Tetanus, and ET with Tetanus cover the course. A vaccine
    registered without programmes makes the record unknown: not refused."""
    names = set(credited)
    treatment = {
        programme.name
        for programme in programmes
        if programme.event_type == HealthEventType.TREATMENT.value
    }
    if names & treatment:
        return _unprocessable(VACCINE_TREATMENT_PROGRAMME_DETAIL)
    if not products or any(not product.programmes for product in products):
        return None
    cover = {name for product in products for name in product.programmes}
    if PRE_KIDDING_ET_TEMPLATE in cover:
        cover |= PRE_KIDDING_COUNTS_AS
    if cover >= PRE_KIDDING_COUNTS_AS:
        cover.add(PRE_KIDDING_ET_TEMPLATE)
    if names - cover:
        return _unprocessable(VACCINE_PROGRAMME_DETAIL)
    return None


def programme_refusal(inputs: MedicineInputs) -> ReasonedHTTPException:
    """The record's programme cannot be given by what it names (I18): a
    deworming record (a seller's dose has its own path), or the
    anti-coccidial drench."""
    if inputs.event_type == HealthEventType.DEWORMING.value:
        return _unprocessable(
            PROGRAMME_SELLER_DETAIL if inputs.given_before_purchase else PROGRAMME_DEWORMER_DETAIL
        )
    return _unprocessable(PROGRAMME_COCCIDIOSTAT_DETAIL)


def alternatives_refusal(groups: Sequence[Sequence[str]]) -> ReasonedHTTPException:
    return ReasonedHTTPException(
        422,
        detail=MEDICINE_ALTERNATIVES_DETAIL.format(
            groups="; ".join(" or ".join(group) for group in groups)
        ),
        reason=MEDICINE_ALTERNATIVES_REASON,
        # Each group's codes joined with ","; ErrorOut.params holds flat lists.
        params={"groups": [",".join(group) for group in groups]},
    )


def strength_refusal(
    substance: str, typed: Decimal, stated: Sequence[ref.StatedStrength]
) -> ReasonedHTTPException:
    """422 STRENGTH_MISMATCH: the strength typed for ``substance`` agrees with
    none of the figures the product's composition (or, stating none, its name)
    states for it (ref.strength_contradiction); each figure as written and in
    mg per ml."""
    return ReasonedHTTPException(
        422,
        detail=STRENGTH_MISMATCH_DETAIL.format(
            substance=substance,
            typed=ref.format_strength(typed),
            stated="; ".join(
                f"{item.written} = {ref.format_strength(item.mg_per_ml)} mg per ml"
                for item in stated
            ),
        ),
        reason=STRENGTH_MISMATCH_REASON,
        params={
            "substance": substance,
            "typed": ref.format_strength(typed),
            "stated": [item.written for item in stated],
            "mg_per_ml": [ref.format_strength(item.mg_per_ml) for item in stated],
        },
    )


async def resolve_record_medicines(
    db: AsyncSession,
    farm_id: int,
    inputs: MedicineInputs,
    animal_ids: Sequence[int],
    *,
    check: bool = False,
) -> ResolvedMedicines:
    """Resolve a record's medicines (design D1-D8) or raise its 422.

    ``check`` (the medicine check): a banned drug and unanswered
    alternatives are returned (``prohibited``, ``alternatives``, every
    member taken as given) instead of refused; every other refusal raises
    as the write's does.

    Products: 1-4 active ids of this farm, of the type's kind (vaccines on a
    VACCINE record, medicines on TREATMENT, DEWORMING and VITAMIN). A typed
    name equal to one active product's name (of the type's kind) links it; a
    name equal only to archived products' names links nothing but takes
    their ingredients and hold. Refused, in this order (I30): a product of
    another farm or kind; prohibited_already_given with products; any banned
    drug in the products, the product text or the target (never on an
    exam), unless prohibited_already_given; the flag without a banned drug;
    free text naming alternatives until alternatives_given says which was
    given; no_medicine_given on a record naming a medicine, a hold or a
    course, and on a treatment filed under any TREATMENT programme or for
    coccidiosis (I19); course_days off the dosing types; a deworming record
    or the anti-coccidial drench whose named sources cannot give its
    programme (I18: each product, else each archived name, else each part of
    the free text, else each part of the target; a source the reference
    cannot read may give it); omissions on a vaccine record, omissions
    naming animals or products not on the record or leaving an animal no
    product, and on a programme record leaving one no medicine that gives
    the programme.
    """
    event_type = inputs.event_type
    kind = _product_kind_for(event_type)
    products: list[ProductFacts] = []
    archived: list[ProductFacts] = []
    if inputs.product_ids:
        if kind is None:
            raise _unprocessable(PRODUCT_TYPE_DETAIL)
        found = {
            product.id: product
            for product in await _product_facts(
                db, farm_id, MedicineProduct.id.in_(list(inputs.product_ids))
            )
        }
        for product_id in inputs.product_ids:
            product = found.get(product_id)
            if product is None or product.archived:
                raise _unprocessable(UNKNOWN_PRODUCT_DETAIL)
            if product.kind != kind:
                raise _unprocessable(PRODUCT_KIND_DETAIL)
            products.append(product)
    elif inputs.product_name and kind is not None:
        matches = await _product_facts(
            db,
            farm_id,
            and_(
                MedicineProduct.kind == kind,
                MedicineProduct.name_key == _name_key(literal(inputs.product_name, String)),
            ),
        )
        active = [product for product in matches if not product.archived]
        if active:
            products.append(active[0])
        else:
            archived = matches
    if inputs.prohibited_already_given and products:
        raise _unprocessable(PROHIBITED_FLAG_DETAIL)
    ordered_products = canonical_order(products)
    product_name = (
        canonical_product_name(ordered_products) if ordered_products else inputs.product_name
    )

    # Refusal (every type but an exam): the products' own text, the typed
    # text and the target.
    target = inputs.disease_target
    prohibited: tuple[str, ...] = ()
    if event_type not in ref.NO_DOSE_EVENT_TYPES:
        scanned = ref.recognized_substances(
            inputs.product_name,
            target,
            *(product.name for product in ordered_products),
            *(product.composition for product in ordered_products),
        )
        prohibited = ref.prohibited_in(scanned)
        if prohibited and not inputs.prohibited_already_given and not check:
            raise prohibited_refusal(prohibited)
    if inputs.prohibited_already_given and not prohibited:
        raise _unprocessable(PROHIBITED_FLAG_DETAIL)

    # Substances of free text (after alternatives) or an archived name.
    text_substances: tuple[str, ...] = ()
    groups: tuple[tuple[str, ...], ...] = ()
    if not ordered_products and inputs.product_name:
        if archived:
            text_substances = ref.ordered(
                (
                    *(code for product in archived for code in product.substances),
                    *ref.recognized_substances(inputs.product_name),
                )
            )
            if inputs.alternatives_given:
                raise _unprocessable(
                    "alternatives_given applies only to a product text with alternatives"
                )
        elif event_type in ref.SUBSTANCE_EVENT_TYPES and not inputs.prohibited_already_given:
            reading = ref.read_alternatives(inputs.product_name)
            groups = reading.groups
            if groups and not inputs.alternatives_given:
                if not check:
                    raise alternatives_refusal(groups)
                # Not answered yet: every member, as "not known" stores them.
                text_substances = ref.ordered(
                    (*reading.given, *(code for group in groups for code in group))
                )
            else:
                try:
                    text_substances = ref.resolve_alternatives(reading, inputs.alternatives_given)
                except ValueError as exc:
                    raise _unprocessable(str(exc)) from None
        elif inputs.prohibited_already_given:
            text_substances = ref.recognized_substances(inputs.product_name)
        elif inputs.alternatives_given:
            raise _unprocessable(
                "alternatives_given applies only to a product text with alternatives"
            )
    elif inputs.alternatives_given:
        raise _unprocessable("alternatives_given applies only to a product text with alternatives")
    target_substances: tuple[str, ...] = ()
    if not ordered_products and not inputs.product_name and event_type in ref.DOSING_EVENT_TYPES:
        target_substances = ref.recognized_substances(target)
    elif inputs.prohibited_already_given:
        target_substances = ref.prohibited_in(ref.recognized_substances(target))

    # no_medicine_given: a treatment naming no product, no recognised drug,
    # no withdrawal and no course.
    if inputs.no_medicine_given and (
        event_type != HealthEventType.TREATMENT.value
        or ordered_products
        or inputs.product_name
        or target_substances
        or inputs.withdrawal_until is not None
        or inputs.withdrawal_authority
        or (inputs.course_days or 1) > 1
    ):
        raise _unprocessable(NO_MEDICINE_DETAIL)
    # I19: a treatment filed under a programme, or for coccidiosis, always
    # gives a medicine (its hold, the drench's 116-day floor and heap).
    if inputs.no_medicine_given and (
        inputs.treatment_programme_link
        or ref.coccidiosis_target(target)
        or ref.coccidiosis_target(inputs.schedule_template_name)
    ):
        raise _unprocessable(NO_MEDICINE_PROGRAMME_DETAIL)
    if inputs.course_days is not None and event_type not in ref.DOSING_EVENT_TYPES:
        raise _unprocessable(COURSE_TYPE_DETAIL)

    # The programme rule (I18): a deworming record gives a dewormer, the
    # anti-coccidial drench a coccidiostat. Skipped only while the check
    # shows an unticked banned drug (the crew answers that first).
    classes = ref.programme_classes(event_type, anti_coccidial=inputs.anti_coccidial_link)
    if check and prohibited and not inputs.prohibited_already_given:
        classes = ()
    givers: frozenset[int] = frozenset()
    if classes:
        if ordered_products:
            givers = ref.programme_givers(
                {product.id: product.substances for product in ordered_products}, classes
            )
            if not givers:
                raise programme_refusal(inputs)
        else:
            sources: tuple[tuple[str, ...], ...]
            if archived:
                sources = tuple(product.substances for product in archived)
            elif inputs.product_name:
                sources = ref.text_part_substances(inputs.product_name, inputs.alternatives_given)
            else:
                sources = ref.text_part_substances(target, None)
            if ref.no_source_gives(sources, classes):
                raise programme_refusal(inputs)

    # Omissions (bucket or batch scope with registered medicines).
    omitted: dict[int, set[int]] = {}
    if inputs.omitted_products:
        if event_type == ref.VACCINE_EVENT_TYPE:
            # A vaccine's credit is read from the record's text, shared by
            # every row: a goat left out of one vaccine would count as
            # given it.
            raise _unprocessable(OMISSION_VACCINE_DETAIL)
        written = set(animal_ids)
        linked = {product.id for product in ordered_products}
        if inputs.scope == "animal" or not linked:
            raise _unprocessable(OMISSION_DETAIL)
        for animal_id, product_id in inputs.omitted_products:
            if animal_id not in written or product_id not in linked:
                raise _unprocessable(OMISSION_DETAIL)
            omitted.setdefault(animal_id, set()).add(product_id)
        if any(left_out >= linked for left_out in omitted.values()):
            raise _unprocessable(OMISSION_DETAIL)
        if classes and any(not (linked - left_out) & givers for left_out in omitted.values()):
            raise _unprocessable(OMISSION_PROGRAMME_DETAIL)

    # A registered vaccine's programmes fill a blank target (archived
    # matches never do).
    disease_target = target
    if event_type == ref.VACCINE_EVENT_TYPE and ordered_products and not target.strip():
        names: list[str] = []
        for product in ordered_products:
            for programme in product.programmes:
                if programme not in names:
                    names.append(programme)
        if names:
            disease_target = " + ".join(names)[:120]
    return ResolvedMedicines(
        inputs=inputs,
        products=ordered_products,
        archived_matches=tuple(archived),
        product_name=product_name,
        text_substances=text_substances,
        target_substances=target_substances,
        alternatives=groups,
        prohibited=prohibited,
        disease_target=disease_target,
        omitted={animal_id: frozenset(ids) for animal_id, ids in omitted.items()},
    )


# ---------------------------------------------------------------------------
# Per-row withdrawal (design B)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RowFacts:
    """One goat's row of a record: what she was given and her hold."""

    animal_id: int | None
    substances: tuple[str, ...]
    given_product_ids: tuple[int, ...]
    withdrawal: ref.Withdrawal | None
    course_days: int
    first_dose: date
    last_dose: date
    rule_until: date | None
    until: date | None
    manure_heap_until: date | None
    anti_coccidial_unknown: bool
    # The doses the row gives, one per source (ResolvedMedicines.row_sources):
    # two sources holding one drug are that drug twice (round-5 repair).
    sources: tuple[tuple[str, ...], ...] = ()


def _archived_hold(product: ProductFacts) -> ref.Withdrawal | None:
    """An archived product's own hold, read through a typed name equal to
    its name (I21): its withdrawal() on the UNREGISTERED basis, naming the
    product. None when its label holds nothing (a clostridial nil)."""
    own = product.withdrawal()
    if own is None:
        return None
    return ref.Withdrawal(own.days, "UNREGISTERED", own.source_substance, product.id)


def _row_withdrawal(
    resolved: ResolvedMedicines, animal_id: int | None, record_date: date
) -> tuple[ref.Withdrawal | None, tuple[str, ...], bool]:
    """(the row's W, its substances, whether it is a coccidiosis treatment
    naming no coccidiostat)."""
    inputs = resolved.inputs
    event_type = inputs.event_type
    substances = resolved.row_substances(animal_id)
    if event_type in ref.NO_DOSE_EVENT_TYPES:
        return None, substances, False
    if inputs.prohibited_already_given:
        return ref.Withdrawal(ref.PROHIBITED_GIVEN_HOLD_DAYS, "PROHIBITED_GIVEN"), substances, False
    parts: list[ref.Withdrawal | None] = []
    if event_type == ref.VACCINE_EVENT_TYPE:
        # A registered vaccine's label, or an archived one's typed by its
        # exact name; vaccine text alone never holds.
        if resolved.products:
            parts.extend(product.withdrawal() for product in resolved.given_products(animal_id))
        else:
            parts.extend(_archived_hold(product) for product in resolved.archived_matches)
        return ref.combined_withdrawal(parts), substances, False
    if event_type in ref.RECOGNISED_ONLY_EVENT_TYPES:
        if substances:
            parts.append(ref.unregistered_withdrawal(substances, inputs.route))
        return ref.combined_withdrawal(parts), substances, False
    # The dosing types.
    if resolved.products:
        for product in resolved.given_products(animal_id):
            parts.append(product.withdrawal())
            # Recorded as given by another route than its registered one: the
            # longer of the two holds (withdrawal_given_by).
            parts.append(product.withdrawal_given_by(inputs.route))
    elif resolved.archived_matches:
        # The typed-name floor, raised by each archived product's own hold.
        parts.append(ref.unregistered_withdrawal(substances, inputs.route))
        parts.extend(_archived_hold(product) for product in resolved.archived_matches)
    elif inputs.product_name or substances:
        parts.append(ref.unregistered_withdrawal(substances, inputs.route))
    else:
        parts.append(ref.unnamed_withdrawal(event_type, no_medicine_given=inputs.no_medicine_given))
    # I17: a coccidiosis treatment naming no coccidiostat may have been
    # toltrazuril. The resolver refuses 'No medicine was given' on every
    # such record (I19), so the floor never meets it.
    anti_coccidial = (
        event_type == HealthEventType.TREATMENT.value
        and not set(substances) & set(ref.COCCIDIOSTATS)
        and (
            inputs.anti_coccidial_link
            or ref.coccidiosis_target(resolved.disease_target)
            or ref.coccidiosis_target(inputs.schedule_template_name)
        )
    )
    if anti_coccidial:
        rule: ref.WithdrawalRuleName = (
            "TABLE" if resolved.products else "UNREGISTERED" if resolved.named else "UNNAMED"
        )
        parts.append(ref.anti_coccidial_floor(rule))
    return ref.combined_withdrawal(parts), substances, anti_coccidial


def row_facts(
    resolved: ResolvedMedicines, animal_ids: Sequence[int | None], record_date: date
) -> dict[int | None, RowFacts]:
    """Each row's rule (design B): W from what that goat got, counted from
    the last dose day, coalesce(dosed_on, date) + course_days - 1 (I5)."""
    inputs = resolved.inputs
    out: dict[int | None, RowFacts] = {}
    for animal_id in animal_ids:
        withdrawal, substances, anti_coccidial = _row_withdrawal(resolved, animal_id, record_date)
        course = (
            inputs.course_days
            if inputs.course_days is not None
            else ref.default_course_days(substances)
            if inputs.event_type in ref.DOSING_EVENT_TYPES
            else 1
        )
        first = inputs.dosed_on or record_date
        last = ref.last_dose_day(record_date, inputs.dosed_on, course)
        if withdrawal is not None and withdrawal.rule == "PROHIBITED_GIVEN":
            rule_until: date | None = record_date + timedelta(days=ref.PROHIBITED_GIVEN_HOLD_DAYS)
        else:
            rule_until = last + timedelta(days=withdrawal.days) if withdrawal is not None else None
        heap = (
            ref.manure_heap_until(last)
            if ref.needs_manure_heap(substances, anti_coccidial_unknown=anti_coccidial)
            else None
        )
        out[animal_id] = RowFacts(
            animal_id=animal_id,
            substances=substances,
            given_product_ids=tuple(product.id for product in resolved.given_products(animal_id)),
            withdrawal=withdrawal,
            course_days=course,
            first_dose=first,
            last_dose=last,
            rule_until=rule_until,
            until=rule_until,
            manure_heap_until=heap,
            anti_coccidial_unknown=anti_coccidial,
            sources=resolved.row_sources(animal_id),
        )
    return out


def withdrawal_below_rule(until: date) -> ReasonedHTTPException:
    return ReasonedHTTPException(
        422,
        detail=WITHDRAWAL_BELOW_RULE_DETAIL.format(until=until.isoformat()),
        reason=WITHDRAWAL_BELOW_RULE_REASON,
        params={"until": until.isoformat()},
    )


def apply_typed_withdrawal(
    rows: Mapping[int | None, RowFacts], inputs: MedicineInputs, record_date: date
) -> dict[int | None, RowFacts]:
    """The effective withdrawal_until per row (R7): the rule's date when none
    is typed; a typed date at or after every row's rule for all rows; an
    earlier one only with a non-blank withdrawal_authority (else 422
    WITHDRAWAL_BELOW_RULE naming the latest rule date). A row with no rule
    keeps a typed date; a banned drug already given takes only date + 730."""
    typed = inputs.withdrawal_until
    if typed is None:
        return dict(rows)
    if inputs.prohibited_already_given:
        if typed != record_date + timedelta(days=ref.PROHIBITED_GIVEN_HOLD_DAYS):
            raise _unprocessable(PROHIBITED_HOLD_DETAIL)
        return dict(rows)
    rules = [row.rule_until for row in rows.values() if row.rule_until is not None]
    if rules and typed < max(rules) and not inputs.withdrawal_authority:
        raise withdrawal_below_rule(max(rules))
    return {animal_id: replace(row, until=typed) for animal_id, row in rows.items()}


# ---------------------------------------------------------------------------
# Cautions (design E)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MedicineCaution:
    """A caution one goat's row raises (``animal_id`` None for a product
    caution, acknowledged once for the record)."""

    kind: str
    animal_id: int | None
    params: Mapping[str, str | int] = field(default_factory=dict)


@dataclass(frozen=True)
class _PastDose:
    animal_id: int
    first: date
    last: date
    substances: frozenset[str]


async def _past_doses(
    db: AsyncSession,
    farm_id: int,
    animal_ids: Sequence[int],
    *,
    lo: date,
    hi: date,
    substances: Sequence[str],
) -> list[_PastDose]:
    """Live records of these animals giving any of ``substances``, whose
    first dose day falls in [lo, hi] (one statement)."""
    if not animal_ids or not substances:
        return []
    first_day = func.coalesce(HealthEvent.dosed_on, HealthEvent.date)
    rows = (
        await db.execute(
            select(
                HealthEvent.animal_id,
                HealthEvent.date,
                HealthEvent.dosed_on,
                HealthEvent.course_days,
                HealthEvent.substances,
            ).where(
                HealthEvent.farm_id == farm_id,
                HealthEvent.animal_id.in_(sorted(set(animal_ids))),
                first_day >= lo,
                first_day <= hi,
                HealthEvent.substances.has_any(array(list(substances), type_=String)),
                live_health_event(),
            )
        )
    ).all()
    out: list[_PastDose] = []
    for animal_id, day, dosed_on, course, stored in rows:
        if animal_id is None:
            continue
        first = dosed_on or day
        out.append(
            _PastDose(
                int(animal_id),
                first,
                ref.last_dose_day(day, dosed_on, course),
                frozenset(stored or ()),
            )
        )
    return out


async def medicine_cautions(
    db: AsyncSession,
    farm_id: int,
    animals: Sequence[Animal],
    rows: Mapping[int | None, RowFacts],
    *,
    event_type: str,
    exempt: bool = False,
    route: str | None = None,
) -> list[MedicineCaution]:
    """Every acknowledgeable caution the record raises, read under the
    animal locks (I8): the cautions each row's GIVEN substances raise for its
    goat (a treatment, deworming, vitamin or footbath:
    ``_substance_cautions``), then the Bakrid lot's withdrawal for every
    written row whose hold reaches a Bakrid, whatever names its hold, a
    vaccination's included (``_bakrid_cautions``, I20), worded by the
    medicine (medicine-fu-01: ``route`` is the record's, record_route).
    ``exempt``: a seller's dose, a banned drug already given or the empty
    batch-duty close raises none; an exam is never cautioned (an owner
    decision)."""
    if exempt or event_type not in ref.CAUTIONED_HOLD_EVENT_TYPES:
        return []
    by_id = {animal.id: animal for animal in animals}
    cautions: list[MedicineCaution] = []
    if event_type in ref.SUBSTANCE_EVENT_TYPES:
        cautions.extend(await _substance_cautions(db, farm_id, by_id, rows))
    cautions.extend(
        await _bakrid_cautions(
            db,
            farm_id,
            [animal for animal in animals if animal.id in rows],
            rows,
            event_type=event_type,
            route=route,
        )
    )
    return cautions


def record_route(resolved: ResolvedMedicines) -> str | None:
    """The route a record's medicines were given by: the record's own, else
    its registered products' when they share one route class."""
    if resolved.inputs.route:
        return resolved.inputs.route
    classes = {ref.route_class(product.route) for product in resolved.products}
    if resolved.products and len(classes) == 1:
        return resolved.products[0].route
    return None


def acaricide_cautions(
    every: Iterable[str], failures: Mapping[str, TickFailure]
) -> list[MedicineCaution]:
    """The record's acaricide product cautions in the farm's tick state
    (medicine-fu-01, OD-7; ``failures``: farm_tick_failures):

    * ORGANOPHOSPHATE for any organophosphate, in every state (the farm never
      uses one: levamisole's toxicity rises with them);
    * one ACARICIDE_FAILED for every given drug whose class failed on this
      farm, naming each failure ('code:date') and the farm's next drug;
    * NON_PYRETHROID_ACARICIDE for a non-pyrethroid acaricide that has not
      failed: in the PYRETHROID state, and in the AMITRAZ state for classes
      other than amitraz's (``farm_drug`` then names it); never in the VET
      state, where the vet names the drug.

    A single-code caution keeps ``substance``; ``substances`` lists every
    code when there are more (product_cautions_apply marks each row giving
    one)."""
    given = set(every) & set(ref.ACARICIDES)
    cautions: list[MedicineCaution] = []
    organophosphates = ref.ordered(given & set(ref.ORGANOPHOSPHATES))
    if organophosphates:
        params: dict[str, str | int] = {"substance": organophosphates[0]}
        if len(organophosphates) > 1:
            params["substances"] = ",".join(organophosphates)
        cautions.append(MedicineCaution("ORGANOPHOSPHATE", None, params))
    drug = ref.farm_tick_drug(failures)
    failed = ref.ordered(code for code in given if ref.classes_of([code]) & set(failures))
    if failed:
        failed_classes = ref.classes_of(failed)
        classes = [
            cls for cls in ref.ACARICIDE_CLASSES if cls in failures and cls in failed_classes
        ]
        cautions.append(
            MedicineCaution(
                "ACARICIDE_FAILED",
                None,
                {
                    "substances": ",".join(failed),
                    "failures": ",".join(
                        f"{failures[cls].substance}:{failures[cls].on.isoformat()}"
                        for cls in classes
                    ),
                    "next": drug,
                },
            )
        )
    if drug != "VET":
        others = [
            code
            for code in ref.ordered(given & set(ref.NON_PYRETHROID_ACARICIDES))
            if code not in ref.ORGANOPHOSPHATES
            and code not in failed
            and not (drug == "AMITRAZ" and code in ref.FORMAMIDINES)
        ]
        if others:
            params = {"substance": others[0]}
            if len(others) > 1:
                params["substances"] = ",".join(others)
            if drug != "PYRETHROID":
                params["farm_drug"] = drug
            cautions.append(MedicineCaution("NON_PYRETHROID_ACARICIDE", None, params))
    return cautions


async def _substance_cautions(
    db: AsyncSession,
    farm_id: int,
    by_id: Mapping[int, Animal],
    rows: Mapping[int | None, RowFacts],
    *,
    on_the_day: bool = False,
) -> list[MedicineCaution]:
    """The cautions each row's GIVEN substances raise for its goat
    (salicylanilide spacing, the closantel limit, albendazole for females,
    levamisole late in pregnancy or with an organophosphate, one drug given
    twice: DOUBLE_DOSE) and the product's own cautions (an organophosphate,
    a non-pyrethroid acaricide), once for the record.

    A row's doses are counted per source (round-5 repair, RowFacts.sources):
    two of its products, or two parts of its text, that hold one drug are
    two doses of it, never one, so the same salicylanilide from two products
    repeats itself, and any other drug given twice is DOUBLE_DOSE.

    Every dose day of a row's course is judged, never its first day alone
    (I5): a course recorded once with 'Days given' is a dose of each of its
    medicines on each of its days (course_dose_days), exactly as the same
    doses recorded day by day would be. Age and gestation only grow, so
    albendazole's age, an open pregnancy and levamisole's gestation are read
    on the row's last dose day; a salicylanilide given on more than one day
    of the course repeats itself under 21 days; and each day of this
    course and of every earlier one is a closantel dose for the yearly
    limit.

    ``on_the_day`` (services/drench_exclusions): a dose already given is judged,
    so a pregnancy that ended after it still counts on its day."""
    giving = [row for row in rows.values() if row.animal_id in by_id and row.substances]
    if not giving:
        return []
    cautions: list[MedicineCaution] = []
    # Product cautions: once for the record. medicine-fu-01: the acaricides'
    # follow the farm's tick state (read only when one is given), and
    # tilmicosin's label forbids goats.
    every = {code for row in giving for code in row.substances}
    failures = await farm_tick_failures(db, farm_id) if every & set(ref.ACARICIDES) else {}
    cautions.extend(acaricide_cautions(every, failures))
    fatal = ref.ordered(every & set(ref.GOAT_FATAL_SUBSTANCES))
    if fatal:
        cautions.append(MedicineCaution("GOAT_FATAL", None, {"substances": ",".join(fatal)}))
    ids = [row.animal_id for row in giving if row.animal_id is not None]
    first = min(row.first_dose for row in giving)
    last = max(row.last_dose for row in giving)
    # medicine-fu-01: imidocarb meets levamisole, tetramisole or an
    # organophosphate on a dose day (IMIDOCARB_SAME_DAY), in either order.
    watched = (
        *ref.SALICYLANILIDES,
        *ref.IMIDAZOTHIAZOLES,
        *ref.ORGANOPHOSPHATES,
        "imidocarb",
    )
    span_slack = ref.MAX_COURSE_DAYS
    history = await _past_doses(
        db,
        farm_id,
        ids,
        lo=first - timedelta(days=ref.CLOSANTEL_DOSE_WINDOW_DAYS + span_slack),
        hi=last + timedelta(days=ref.CLOSANTEL_DOSE_WINDOW_DAYS),
        substances=watched if every & set(watched) else (),
    )
    by_animal: dict[int, list[_PastDose]] = {}
    for dose in history:
        by_animal.setdefault(dose.animal_id, []).append(dose)
    # Albendazole's open pregnancy and levamisole's gestation on each row's
    # last dose day: one statement per distinct last dose day (one in
    # practice: a record's rows share their dose days unless amprolium's
    # standard course lengthens some), and one for the arrival checks' late
    # pregnancies; none when no row gives either drug.
    pregnant_rows = [
        row
        for row in giving
        if row.animal_id is not None
        and set(row.substances)
        & {"albendazole", *ref.IMIDAZOTHIAZOLES, *ref.TICK_FEVER_PREGNANCY_DRUGS}
    ]
    pregnancy_on: dict[date, dict[int, int]] = {}
    gestation_days = gestation_days_on if on_the_day else open_pregnancy_days
    for day in sorted({row.last_dose for row in pregnant_rows}):
        pregnancy_on[day] = await gestation_days(
            db,
            farm_id,
            [
                row.animal_id
                for row in pregnant_rows
                if row.last_dose == day and row.animal_id is not None
            ],
            day,
        )
    # quarantine-v2 round B, repair 4 (register day 4: 'not for a doe at day
    # 100+ or with a filling udder'): a doe the vet marked visibly late
    # pregnant at arrival counts as late, whatever her record says (repair 5,
    # IR39: the later of the two stages decides), until evidence ends the look.
    looks = await arrival_late_pregnant_looks(
        db, farm_id, [row.animal_id for row in pregnant_rows if row.animal_id is not None]
    )
    for row in giving:
        animal = by_id[row.animal_id] if row.animal_id is not None else None
        if animal is None:
            continue
        given = set(row.substances)
        span = (row.first_dose, row.last_dose)
        past = by_animal.get(animal.id, [])
        pregnancy = pregnancy_on.get(row.last_dose, {})
        look = looks.get(animal.id)
        looks_late = look is not None and look.live_on(row.last_dose)
        course: dict[str, str | int] = (
            {"course_days": row.course_days} if row.last_dose > row.first_dose else {}
        )
        # Q18: salicylanilides less than 21 days apart, in either order: an
        # earlier dose, two doses in one row (two different ones, or one
        # from two of its products or parts of its text: round-5 repair,
        # counted per source), or one given on more than one day of this
        # course.
        if given & set(ref.SALICYLANILIDES):
            near = [
                dose
                for dose in past
                if dose.substances & set(ref.SALICYLANILIDES)
                and ref.dose_span_gap(span, (dose.first, dose.last))
                < ref.SALICYLANILIDE_REPEAT_MIN_DAYS
            ]
            doses_here = max(
                ref.salicylanilide_doses(row.sources), len(given & set(ref.SALICYLANILIDES))
            )
            if (
                near
                or doses_here > 1
                or ref.salicylanilide_course_repeats(given, row.first_dose, row.last_dose)
            ):
                params: dict[str, str | int] = dict(course)
                if near:
                    params["date"] = max(dose.first for dose in near).isoformat()
                cautions.append(MedicineCaution("SALICYLANILIDE_REPEAT", animal.id, params))
        # Closantel at most 3 times in any 365 days, each day of a course a
        # dose (this row's and every earlier record's).
        if "closantel" in given:
            count = ref.closantel_course_exceeded(
                ref.course_dose_days(row.first_dose, row.last_dose),
                (
                    day
                    for dose in past
                    if "closantel" in dose.substances
                    for day in ref.course_dose_days(dose.first, dose.last)
                ),
            )
            if count is not None:
                cautions.append(
                    MedicineCaution("CLOSANTEL_YEARLY_LIMIT", animal.id, {"count": count})
                )
        if animal.sex == "F" and "albendazole" in given:
            dob = animal.effective_dob
            if (
                dob is None
                or dob <= add_months(row.last_dose, -ref.NO_ALBENDAZOLE_FEMALES_FROM_MONTHS)
                or animal.id in pregnancy
                or animal.current_bucket == Bucket.QUARANTINE.value
            ):
                cautions.append(MedicineCaution("ALBENDAZOLE_FEMALE", animal.id))
        if given & set(ref.IMIDAZOTHIAZOLES):
            gestation = pregnancy.get(animal.id)
            if animal.sex == "F" and (
                (gestation is not None and gestation >= ref.NO_LEVAMISOLE_FROM_GESTATION_DAY)
                or looks_late
                or animal.current_bucket in ref.NO_LEVAMISOLE_BUCKETS
            ):
                params = {"gestation_day": gestation, **course} if gestation is not None else {}
                cautions.append(MedicineCaution("LEVAMISOLE_LATE_PREGNANCY", animal.id, params))
        gives_op = bool(given & set(ref.ORGANOPHOSPHATES))
        gives_lev = bool(given & set(ref.IMIDAZOTHIAZOLES))
        if (gives_op and gives_lev) or any(
            ref.dose_span_gap(span, (dose.first, dose.last)) == 0
            and (
                (gives_lev and dose.substances & set(ref.ORGANOPHOSPHATES))
                or (gives_op and dose.substances & set(ref.IMIDAZOTHIAZOLES))
            )
            for dose in past
        ):
            cautions.append(MedicineCaution("LEVAMISOLE_WITH_ORGANOPHOSPHATE", animal.id))
        double = _double_dose(row, given, past)
        if double is not None:
            cautions.append(MedicineCaution("DOUBLE_DOSE", animal.id, double))
        same_day = _imidocarb_same_day(given, span, past)
        if same_day is not None:
            cautions.append(MedicineCaution("IMIDOCARB_SAME_DAY", animal.id, same_day))
        # medicine-fu-01: buparvaquone or imidocarb for a doe in an open
        # pregnancy (read on the row's last dose day), or one the vet saw late
        # in pregnancy at arrival (repair 4: no gestation day to name).
        fever_drugs = ref.ordered(given & set(ref.TICK_FEVER_PREGNANCY_DRUGS))
        gestation = pregnancy.get(animal.id)
        if fever_drugs and animal.sex == "F" and (gestation is not None or looks_late):
            cautions.append(
                MedicineCaution(
                    "TICK_FEVER_PREGNANCY",
                    animal.id,
                    {
                        "substance": fever_drugs[0],
                        **({"gestation_day": gestation} if gestation is not None else {}),
                    },
                )
            )
    return cautions


# The drugs that meet imidocarb on a dose day (IMIDOCARB_SAME_DAY): both block
# cholinesterase (DAHD's 2025 guidelines name imidocarb a cholinesterase
# inhibitor; MSD: levamisole's toxicity rises with organophosphates).
_IMIDOCARB_PARTNERS: frozenset[str] = frozenset((*ref.IMIDAZOTHIAZOLES, *ref.ORGANOPHOSPHATES))


def _imidocarb_same_day(
    given: set[str], span: tuple[date, date], past: Sequence[_PastDose]
) -> dict[str, str | int] | None:
    """IMIDOCARB_SAME_DAY's params for one goat's row, or None: the row gives
    imidocarb and a partner (levamisole, tetramisole or an organophosphate)
    in the row or on a live record whose dose span meets this one (every
    course day counts), or it gives a partner and such a record gave
    imidocarb. ``with``: the partners involved; ``leave``: the partners of
    this row ('Gave the rest' leaves them out; with none here the caution can
    only be acknowledged)."""
    in_row = ref.ordered(given & _IMIDOCARB_PARTNERS)
    meeting = [dose for dose in past if ref.dose_span_gap(span, (dose.first, dose.last)) == 0]
    if "imidocarb" in given:
        partners = ref.ordered(
            {*in_row, *(code for dose in meeting for code in dose.substances & _IMIDOCARB_PARTNERS)}
        )
    elif in_row and any("imidocarb" in dose.substances for dose in meeting):
        partners = in_row
    else:
        return None
    if not partners:
        return None
    params: dict[str, str | int] = {"with": ",".join(partners)}
    if in_row:
        params["leave"] = ",".join(in_row)
    return params


def _double_dose(
    row: RowFacts, given: set[str], past: Sequence[_PastDose]
) -> dict[str, str | int] | None:
    """DOUBLE_DOSE's params for one goat's row, or None (round-5 repair: a
    goat's doses are counted per source). One drug given twice in this
    handling: two of the row's sources hold it (ref.doubled_drugs: two
    products, a product and a combination holding it, two parts of the
    text; levamisole with tetramisole is levamisole twice), except a
    salicylanilide, which SALICYLANILIDE_REPEAT words. Or levamisole (or
    tetramisole) on a dose day of another live record of hers that gave one
    (their dose spans meet, as for the organophosphate): its 12 mg/kg is a
    hard maximum (CAL-DEWORMING), so a second dose that day doubles it
    ({"date"}: that record's first dose day; {"earlier"}: the row's own
    levamisole or tetramisole, joined with ','). Every course day counts
    (I5). ``substances``: the row's own substances of every drug it gives
    twice, joined with ','."""
    doubled = {drug for drug in ref.doubled_drugs(row.sources) if drug not in ref.SALICYLANILIDES}
    span = (row.first_dose, row.last_dose)
    earlier = [
        dose
        for dose in past
        if given & set(ref.IMIDAZOTHIAZOLES)
        and dose.substances & set(ref.IMIDAZOTHIAZOLES)
        and ref.dose_span_gap(span, (dose.first, dose.last)) == 0
    ]
    if earlier:
        doubled |= {ref.drug_of(code) for code in given & set(ref.IMIDAZOTHIAZOLES)}
    if not doubled:
        return None
    codes = ref.ordered(code for code in given if ref.drug_of(code) in doubled)
    params: dict[str, str | int] = {"substances": ",".join(codes or ref.ordered(doubled))}
    if earlier:
        params["date"] = max(dose.first for dose in earlier).isoformat()
        params["earlier"] = ",".join(ref.ordered(given & set(ref.IMIDAZOTHIAZOLES)))
    return params


def given_earlier(cautions: Iterable[MedicineCaution]) -> dict[int, tuple[str, ...]]:
    """Each goat's drugs another live record already gave her on a dose day
    of this record (a DOUBLE_DOSE caution's ``earlier``): the check's dose
    lines show them no dose (dose_lines' ``already_given``)."""
    out: dict[int, tuple[str, ...]] = {}
    for caution in cautions:
        if caution.kind != "DOUBLE_DOSE" or caution.animal_id is None:
            continue
        earlier = str(caution.params.get("earlier") or "")
        codes = tuple(code for code in earlier.split(",") if code)
        if codes:
            out[caution.animal_id] = codes
    return out


def festivals_reached(first_dose: date, until: date) -> list[date]:
    """The Bakrids whose lot a row dosed first on ``first_dose`` and holding
    to ``until`` takes a male out of, earliest first: by the lot clause's
    own test (dashboard.withdrawal_clear_on with the catch-up), its first
    dose falls before the festival's catch-up day and its hold runs into the
    festival. The first is the guarded Bakrid of the first dose day; each
    next one the guarded Bakrid of the previous one's catch-up day, while
    the hold still reaches it. The calendar is read only through
    guarded_bakrid (None past the embedded calendar: nothing reached)."""
    reached: list[date] = []
    festival = guarded_bakrid(first_dose)
    while festival is not None and withdrawal_runs_into_bakrid(until, festival):
        reached.append(festival)
        festival = guarded_bakrid(bakrid_catch_up_day(festival))
    return reached


async def _bakrid_cautions(
    db: AsyncSession,
    farm_id: int,
    animals: Sequence[Animal],
    rows: Mapping[int | None, RowFacts],
    *,
    event_type: str = "",
    route: str | None = None,
) -> list[MedicineCaution]:
    """CAL-BAKRID A (I20): a male of a Bakrid's lot whose written row would
    take him out of it, whatever names the hold: judged from the row's
    first dose day against every Bakrid its effective hold reaches
    (festivals_reached), exactly as the lot clause removes him, and
    cautioned once, for the earliest such Bakrid whose lot (read before the
    write) holds him. ``hold`` is "typed" when the medicine's rule alone
    would not reach that Bakrid (the 'Withdrawal until' typed does). One lot
    statement per Bakrid some male's row reaches; none otherwise.
    medicine-fu-01 (OD-16): ``medicine`` words it by what the row gives
    (ref.bakrid_medicine_kind: ANTIBIOTIC, DRENCH or OTHER)."""
    reached: dict[int, list[date]] = {}
    by_festival: dict[date, list[int]] = {}
    for animal in animals:
        row = rows.get(animal.id)
        if row is None or row.until is None or animal.sex != "M":
            continue
        festivals = festivals_reached(row.first_dose, row.until)
        if festivals:
            reached[animal.id] = festivals
        for festival in festivals:
            by_festival.setdefault(festival, []).append(animal.id)
    in_lot: dict[date, set[int]] = {}
    for festival, ids in sorted(by_festival.items()):
        in_lot[festival] = set(
            (
                await db.execute(
                    select(Animal.id).where(
                        Animal.farm_id == farm_id, Animal.id.in_(ids), qurbani_cohort(festival)
                    )
                )
            ).scalars()
        )
    cautions: list[MedicineCaution] = []
    for animal in animals:
        lot_of = next((day for day in reached.get(animal.id, ()) if animal.id in in_lot[day]), None)
        if lot_of is None:
            continue
        row = rows[animal.id]
        params: dict[str, str | int] = {"festival": lot_of.isoformat()}
        if row.rule_until is None or not withdrawal_runs_into_bakrid(row.rule_until, lot_of):
            params["hold"] = "typed"
        params["medicine"] = ref.bakrid_medicine_kind(event_type, row.substances, route)
        cautions.append(MedicineCaution("BAKRID_WITHDRAWAL", animal.id, params))
    return cautions


def unacknowledged(
    cautions: Sequence[MedicineCaution], acknowledged: Iterable[tuple[str, int | None]]
) -> list[MedicineCaution]:
    """The cautions no exact {kind, animal_id} acknowledgement answers."""
    given = set(acknowledged)
    return [caution for caution in cautions if (caution.kind, caution.animal_id) not in given]


MEDICINE_CAUTION_LISTED = 10


def caution_refusal(
    unanswered: Sequence[MedicineCaution], tags: Mapping[int, str]
) -> ReasonedHTTPException:
    """409 MEDICINE_CAUTION {tags, kinds, more}: the first unanswered
    cautions (a product caution's tag is empty)."""
    listed = list(unanswered[:MEDICINE_CAUTION_LISTED])
    more = len(unanswered) - len(listed)
    names = [
        f"{tags.get(caution.animal_id, '') if caution.animal_id is not None else 'every animal'}"
        f" ({caution.kind})"
        for caution in listed
    ]
    animals = ", ".join(names) + (f" and {more} more" if more else "")
    return lifecycle_conflict(
        detail=MEDICINE_CAUTION_DETAIL.format(animals=animals),
        reason=MEDICINE_CAUTION_REASON,
        params={
            "tags": [
                tags.get(caution.animal_id, "") if caution.animal_id is not None else ""
                for caution in listed
            ],
            "kinds": [caution.kind for caution in listed],
            "more": more,
        },
    )


def stored_cautions(
    cautions: Sequence[MedicineCaution], row: RowFacts, *, prohibited: bool
) -> tuple[str, ...]:
    """The kinds a row stores: the acknowledged cautions of its own goat, the
    record's product cautions whose substance this row gave (a goat left
    out of the organophosphate carries no mark), and PROHIBITED_GIVEN for a
    banned drug already given. The one place the marks are computed."""
    kinds = {
        caution.kind
        for caution in cautions
        if caution.animal_id is not None and caution.animal_id == row.animal_id
    } | {caution.kind for caution in product_cautions_apply(cautions, row)}
    if prohibited:
        kinds.add("PROHIBITED_GIVEN")
    return tuple(kind for kind in ref.STORED_CAUTION_KINDS if kind in kinds)


def product_cautions_apply(
    cautions: Sequence[MedicineCaution], row: RowFacts
) -> list[MedicineCaution]:
    """A product caution applies to a row that gave one of its substances
    (``substances``, a comma list, else ``substance``)."""
    given = set(row.substances)
    applying: list[MedicineCaution] = []
    for caution in cautions:
        if caution.animal_id is not None:
            continue
        listed = str(caution.params.get("substances") or caution.params.get("substance") or "")
        if {code for code in listed.split(",") if code} & given:
            applying.append(caution)
    return applying


# ---------------------------------------------------------------------------
# Prescriptions (medicine-fu-01, pa-22 parts 2-3)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PrescriptionFacts:
    """The record's prescription fields (HealthEventIn), stripped."""

    vet_name: str = ""
    prescription_ref: str = ""
    justification_kind: str | None = None
    justification: str = ""
    prescription_missing: bool = False


@dataclass(frozen=True)
class PrescriptionAsk:
    """What the record's paperwork needs (MedicineCheckOut.prescription)."""

    substances: tuple[str, ...]
    reserve: tuple[str, ...]
    category: str | None
    culture_only: bool
    culture_reason: str | None


@dataclass(frozen=True)
class PrescriptionOutcome:
    """Each row's prescription state (None: no paperwork substance) and the
    codes a refusal names (empty when nothing is refused)."""

    states: Mapping[int | None, str | None]
    prescription_for: tuple[str, ...] = ()
    justification_for: tuple[str, ...] = ()
    culture_for: tuple[str, ...] = ()
    ask: PrescriptionAsk | None = None

    @property
    def refused(self) -> bool:
        return bool(self.prescription_for or self.justification_for or self.culture_for)

    @property
    def missing(self) -> bool:
        return any(state == "MISSING" for state in self.states.values())


async def _bakrid_lot_reserve_males(
    db: AsyncSession,
    farm_id: int,
    by_id: Mapping[int, Animal],
    rows: Sequence[RowFacts],
) -> set[int]:
    """The males whose reserve-antibiotic row falls RESERVE_BAKRID_WINDOW_DAYS
    or fewer days before the Bakrid (guarded_bakrid of the first dose day)
    whose lot holds them: one statement per such Bakrid, none when no male
    row gives a reserve drug."""
    by_festival: dict[date, list[int]] = {}
    for row in rows:
        animal = by_id.get(row.animal_id) if row.animal_id is not None else None
        if animal is None or animal.sex != "M":
            continue
        if ref.row_importance(row.substances) not in ("A", "B"):
            continue
        festival = guarded_bakrid(row.first_dose)
        if festival is None or (festival - row.first_dose).days > ref.RESERVE_BAKRID_WINDOW_DAYS:
            continue
        by_festival.setdefault(festival, []).append(animal.id)
    found: set[int] = set()
    for festival, ids in sorted(by_festival.items()):
        found |= set(
            (
                await db.execute(
                    select(Animal.id).where(
                        Animal.farm_id == farm_id, Animal.id.in_(ids), qurbani_cohort(festival)
                    )
                )
            ).scalars()
        )
    return found


async def prescription_needs(
    db: AsyncSession,
    farm_id: int,
    animals: Sequence[Animal],
    rows: Mapping[int | None, RowFacts],
    *,
    seller: bool,
    prohibited_given: bool,
    facts: PrescriptionFacts,
) -> PrescriptionOutcome:
    """The prescription rule (C1), shared by the medicine check and the
    write. A row giving a paperwork substance (an antibiotic, NSAID, tick
    fever medicine or refused drug) is SELLER on a seller's dose; PRESCRIBED
    with the vet's name and the prescription's reference and, for a reserve
    (AMEG A or B) antibiotic, a justification (only a culture result for a
    category A row or a male of a Bakrid's lot within
    RESERVE_BAKRID_WINDOW_DAYS of it); else MISSING when it is a banned drug
    already given or the record says the medicine was already given without
    the paperwork (``prescription_missing``); else refused. The check reads
    only ``ask`` (it never refuses)."""
    by_id = {animal.id: animal for animal in animals}
    needing = [row for row in rows.values() if set(row.substances) & set(ref.PAPERWORK_SUBSTANCES)]
    states: dict[int | None, str | None] = {row.animal_id: None for row in rows.values()}
    if not needing:
        return PrescriptionOutcome(states)
    if seller:
        return PrescriptionOutcome({**states, **{row.animal_id: "SELLER" for row in needing}})
    lot = await _bakrid_lot_reserve_males(db, farm_id, by_id, needing)
    rx_ok = bool(facts.vet_name.strip() and facts.prescription_ref.strip())
    prescription_for: set[str] = set()
    justification_for: set[str] = set()
    culture_for: set[str] = set()
    categories: list[str] = []
    culture_reasons: set[str] = set()
    for row in needing:
        need = set(row.substances) & set(ref.PAPERWORK_SUBSTANCES)
        category = ref.row_importance(row.substances)
        if category is not None:
            categories.append(category)
        reserve_codes = set(row.substances) & set(ref.RESERVE_CODES)
        reserve = category in ("A", "B")
        culture_only = category == "A" or (reserve and row.animal_id in lot)
        if category == "A":
            culture_reasons.add("CATEGORY_A")
        elif culture_only:
            culture_reasons.add("BAKRID_LOT")
        justified = bool(facts.justification_kind and facts.justification.strip())
        just_ok = not reserve or (
            justified and (not culture_only or facts.justification_kind == "CULTURE")
        )
        if rx_ok and just_ok:
            states[row.animal_id] = "PRESCRIBED"
        elif prohibited_given or facts.prescription_missing:
            states[row.animal_id] = "MISSING"
        else:
            if not rx_ok:
                prescription_for |= need
            if reserve and not just_ok:
                (culture_for if culture_only else justification_for).update(reserve_codes)
    order = {"D": 0, "C": 1, "B": 2, "A": 3}
    ask = PrescriptionAsk(
        substances=ref.ordered(
            code for row in needing for code in row.substances if code in ref.PAPERWORK_SUBSTANCES
        ),
        reserve=ref.ordered(
            code for row in needing for code in row.substances if code in ref.RESERVE_CODES
        ),
        category=max(categories, key=lambda item: order[item]) if categories else None,
        culture_only=bool(culture_reasons),
        culture_reason=(
            "CATEGORY_A"
            if "CATEGORY_A" in culture_reasons
            else "BAKRID_LOT"
            if culture_reasons
            else None
        ),
    )
    return PrescriptionOutcome(
        states,
        prescription_for=ref.ordered(prescription_for),
        justification_for=ref.ordered(justification_for),
        culture_for=ref.ordered(culture_for),
        ask=ask,
    )


def prescription_refusal(outcome: PrescriptionOutcome) -> ReasonedHTTPException:
    """409 PRESCRIPTION_REQUIRED {prescription_for, justification_for,
    culture_for}."""
    names = ref.ordered(
        (*outcome.prescription_for, *outcome.justification_for, *outcome.culture_for)
    )
    return lifecycle_conflict(
        detail=PRESCRIPTION_REQUIRED_DETAIL.format(names=", ".join(names)),
        reason=PRESCRIPTION_REQUIRED_REASON,
        params={
            "prescription_for": list(outcome.prescription_for),
            "justification_for": list(outcome.justification_for),
            "culture_for": list(outcome.culture_for),
        },
    )


async def add_prescription_review(
    db: AsyncSession,
    farm_id: int,
    events: Sequence[HealthEvent],
    *,
    tags: Mapping[int, str],
    due: date,
) -> Task | None:
    """One HEALTH_CHECK duty for the vet (C4) when the entry saved a row
    MISSING its prescription (already given without it, or a banned drug
    already given): it names the drugs, the dose day, the goats (a bounded
    list) and the entry; it has no animal link, so a sale or death never
    closes it, and it closes with Done once reviewed. None when no row is
    MISSING."""
    missing = [event for event in events if event.prescription_state == "MISSING"]
    if not missing:
        return None
    drugs = ref.ordered(
        code
        for event in missing
        for code in event.substances or ()
        if code in ref.PAPERWORK_SUBSTANCES
    )
    dose_date = missing[0].dosed_on or missing[0].date
    all_tags = [
        tags.get(event.animal_id, "") if event.animal_id is not None else "" for event in missing
    ]
    shown = all_tags[:PRESCRIPTION_REVIEW_TAGS]
    title = fit_tags(
        f"Prescription review: {', '.join(drugs)} given on {dose_date.isoformat()} to ",
        all_tags,
        " with no vet's prescription recorded",
    )
    return await _add_task(
        db,
        farm_id,
        title,
        due,
        TaskCategory.HEALTH_CHECK,
        title_key=PRESCRIPTION_REVIEW_KEY,
        title_args={
            "drugs": list(drugs),
            "dose_date": dose_date.isoformat(),
            "tags": shown,
            "more": len(all_tags) - len(shown),
            "entry_id": missing[0].entry_id,
        },
    )


# ---------------------------------------------------------------------------
# Information notes, pairs and doses (the check only)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MedicineNote:
    kind: str
    animal_id: int | None
    params: Mapping[str, str | int] = field(default_factory=dict)


def information_notes(
    rows: Mapping[int | None, RowFacts],
    pairs: Mapping[int, ref.RoutinePair | None],
    *,
    event_type: str,
) -> list[MedicineNote]:
    """SALE_STOCK_PAIR (closantel for a goat whose pair is fenbendazole +
    levamisole) and SINGLE_DRENCH_GROUP (a deworming giving one drench group,
    except a fluke drug alone): never stored, never a refusal."""
    notes: list[MedicineNote] = []
    for animal_id, row in rows.items():
        if animal_id is None:
            continue
        if "closantel" in row.substances and pairs.get(animal_id) == "SALE_STOCK_OR_KID":
            notes.append(MedicineNote("SALE_STOCK_PAIR", animal_id))
        if ref.single_drench_group(event_type, row.substances):
            notes.append(MedicineNote("SINGLE_DRENCH_GROUP", animal_id))
    return notes


async def routine_pairs(
    db: AsyncSession, farm_id: int, animals: Sequence[Animal], dose_day: date
) -> dict[int, ref.RoutinePair | None]:
    """The routine pair for each goat on the dose day (routine_pair_for).
    Two statements: the pending weaning litter checks, and the Bakrid lot."""
    from .kidding import KID_WEANING_PARASITE_CHECK_KEY

    ids = [animal.id for animal in animals]
    if not ids:
        return {}
    pending = set(
        (
            await db.execute(
                select(KidEntry.animal_id)
                .join(KiddingRecord, KiddingRecord.id == KidEntry.kidding_record_id)
                .join(
                    Task,
                    and_(
                        Task.farm_id == farm_id,
                        Task.breeding_record_id == KiddingRecord.breeding_record_id,
                        Task.title_key == KID_WEANING_PARASITE_CHECK_KEY,
                        Task.status == TaskStatus.PENDING.value,
                    ),
                )
                .where(KidEntry.farm_id == farm_id, KidEntry.animal_id.in_(ids))
            )
        ).scalars()
    )
    festival = guarded_bakrid(dose_day)
    lot: set[int] = set()
    if festival is not None and (festival - dose_day).days <= ref.ROUTINE_PAIR_SALE_WITHIN_DAYS:
        lot = set(
            (
                await db.execute(
                    select(Animal.id).where(
                        Animal.farm_id == farm_id, Animal.id.in_(ids), qurbani_cohort(festival)
                    )
                )
            ).scalars()
        )
    out: dict[int, ref.RoutinePair | None] = {}
    for animal in animals:
        age = animal.age_months_on(dose_day)
        out[animal.id] = ref.routine_pair_for(
            under_two_months=age is not None and age < ref.YOUNG_KID_OWN_WEIGHT_MAX_AGE_MONTHS,
            bucket=animal.current_bucket,
            sex=animal.sex,
            weaning_check_pending=animal.id in pending,
            in_bakrid_lot=animal.id in lot,
            bakrid_days_away=(festival - dose_day).days if festival is not None else None,
        )
    return out


@dataclass(frozen=True)
class DoseLine:
    """One goat's dose of one product (the check only). ``note``: WEIGH_FIRST
    (levamisole or a salicylanilide without a weight from the dose day, or
    no weight at all), BY_LABEL (a combination product), NO_STRENGTH (mg
    only: the product has no strength, one its own composition or name
    contradicts, or it is a bolus, tablet, powder or paste), NO_ALBENDAZOLE
    (a female 6 months or older), FROM_LIST (typed text: choose the product
    from the list for doses), DOUBLE_DOSE (no dose: an earlier product of
    her row already gives ``substance``'s drug, so this one would give it
    twice), GIVEN_EARLIER (no dose: another record already gave her
    ``substance``'s drug on this dose day, levamisole's same-day rule)."""

    animal_id: int
    product_id: int | None
    substance: str | None
    weight_kg: Decimal | None
    weight_date: date | None
    band_kg: Decimal | None
    mg: Decimal | None
    ml: Decimal | None
    own_weight: bool
    dilute: bool
    note: str | None


async def latest_weights(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], on: date
) -> dict[int, tuple[Decimal, date]]:
    """Each goat's latest weight on or before ``on`` (one DISTINCT ON statement)."""
    if not animal_ids:
        return {}
    rows = (
        await db.execute(
            select(WeightRecord.animal_id, WeightRecord.weight_kg, WeightRecord.date)
            .where(
                WeightRecord.farm_id == farm_id,
                WeightRecord.animal_id.in_(sorted(set(animal_ids))),
                WeightRecord.date <= on,
            )
            .order_by(WeightRecord.animal_id, WeightRecord.date.desc(), WeightRecord.id.desc())
            .distinct(WeightRecord.animal_id)
        )
    ).all()
    return {int(animal_id): (Decimal(str(kg)), day) for animal_id, kg, day in rows}


# quarantine-v2 round B, repair 1 (IR11): where a dose line's weight came from.
WEIGHT_SOURCE_ARRIVAL_CHECK = "ARRIVAL_CHECK"
WEIGHT_SOURCE_WEIGHED = "WEIGHED"
WEIGHT_SOURCE_BATCH_ESTIMATE = "BATCH_ESTIMATE"
WEIGHT_SOURCE_ENTRY = "ENTRY"
_BATCH_ESTIMATE_NOTE = "Estimated from purchase batch average"
_ENTRY_NOTES = frozenset({"Entry weight", "Arrival weight (individual)"})


async def latest_weights_and_sources(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], on: date
) -> tuple[dict[int, tuple[Decimal, date]], dict[int, str]]:
    """Each goat's latest weight on or before ``on`` (latest_weights' row, in
    the same one DISTINCT ON statement) and where it came from: ARRIVAL_CHECK
    (the quarantine arrival check), BATCH_ESTIMATE (a purchase stub's batch
    average), ENTRY (a weight given when the goat was entered or bought) or
    WEIGHED."""
    if not animal_ids:
        return {}, {}
    rows = (
        await db.execute(
            select(
                WeightRecord.animal_id,
                WeightRecord.weight_kg,
                WeightRecord.date,
                WeightRecord.notes,
                WeightRecord.quarantine_goat_check_id,
            )
            .where(
                WeightRecord.farm_id == farm_id,
                WeightRecord.animal_id.in_(sorted(set(animal_ids))),
                WeightRecord.date <= on,
            )
            .order_by(WeightRecord.animal_id, WeightRecord.date.desc(), WeightRecord.id.desc())
            .distinct(WeightRecord.animal_id)
        )
    ).all()
    weights: dict[int, tuple[Decimal, date]] = {}
    sources: dict[int, str] = {}
    for animal_id, kg, day, notes, check_id in rows:
        weights[int(animal_id)] = (Decimal(str(kg)), day)
        if check_id is not None:
            sources[int(animal_id)] = WEIGHT_SOURCE_ARRIVAL_CHECK
        elif notes == _BATCH_ESTIMATE_NOTE:
            sources[int(animal_id)] = WEIGHT_SOURCE_BATCH_ESTIMATE
        elif notes in _ENTRY_NOTES:
            sources[int(animal_id)] = WEIGHT_SOURCE_ENTRY
        else:
            sources[int(animal_id)] = WEIGHT_SOURCE_WEIGHED
    return weights, sources


def dose_lines(
    resolved: ResolvedMedicines,
    animals: Sequence[Animal],
    weights: Mapping[int, tuple[Decimal, date]],
    dose_day: date,
    last_dose_days: Mapping[int, date] | None = None,
    already_given: Mapping[int, Iterable[str]] | None = None,
) -> list[DoseLine]:
    """The doses the check shows (design G): single-ingredient by-mouth
    registered products with a dose rate, on a record given by mouth (its
    route empty or by mouth: these are doses by mouth); levamisole and the
    salicylanilides only on a weight from the dose day (a quarantined goat's
    arrival weight counts); a kid under 2 months by its own weight for every
    drug. No albendazole dose for a female who is 6 months or older on any
    dose day of the course: her age on her row's last dose day
    (``last_dose_days``, the first dose day when absent), as
    ALBENDAZOLE_FEMALE reads it. An ml is worked out only from a strength
    the product's own composition and name do not contradict
    (ref.strength_contradiction; the register refuses one), and never for a
    bolus, tablet, capsule, powder, granules or paste (ref.solid_dose_form:
    its strength is not mg per ml): otherwise the line shows the mg only
    (NO_STRENGTH). Each drug is dosed once per goat (round-5 repair): a
    product of her row giving a drug an earlier one (in the record's
    canonical order, by mouth or not) already gives shows no dose
    (DOUBLE_DOSE), and one giving levamisole another record already gave her
    on its dose day (``already_given``, given_earlier) shows none either
    (GIVEN_EARLIER): the lines never show one drug twice for a goat, nor a
    second levamisole dose on one day. (A closantel-type drug within 21 days
    of an earlier one keeps its line beside its SALICYLANILIDE_REPEAT mark,
    which the crew reads first: 'do not give the goat the drug its mark
    names'.)"""
    lines: list[DoseLine] = []
    if resolved.inputs.event_type not in ref.DOSING_EVENT_TYPES:
        return lines
    record_route = resolved.inputs.route
    by_mouth = not record_route or ref.route_class(record_route) == "ORAL"
    strengths: dict[tuple[int, str], Decimal | None] = {}

    def checked_strength(product: ProductFacts, substance: str) -> Decimal | None:
        key = (product.id, substance)
        if key not in strengths:
            strength = product.strength(substance)
            if strength is not None and (
                ref.solid_dose_form(product.name, product.composition)
                or ref.strength_contradiction(
                    (product.composition, product.name), substance, product.substances, strength
                )
            ):
                strength = None
            strengths[key] = strength
        return strengths[key]

    for animal in animals:
        weight = weights.get(animal.id)
        age = animal.age_months_on(dose_day)
        age_at_last = animal.age_months_on((last_dose_days or {}).get(animal.id, dose_day))
        young = age is not None and age < ref.YOUNG_KID_OWN_WEIGHT_MAX_AGE_MONTHS
        if not resolved.products:
            if resolved.inputs.product_name and resolved.text_substances:
                lines.append(
                    DoseLine(
                        animal.id,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        young,
                        False,
                        "FROM_LIST",
                    )
                )
            continue
        quarantine_since = (
            animal.purchase_date if animal.current_bucket == Bucket.QUARANTINE.value else None
        )
        # The drugs (ref.drug_of) another record already gave her on this
        # dose day, and those an earlier product of her row gives.
        earlier = {ref.drug_of(code) for code in (already_given or {}).get(animal.id, ())}
        dosed: set[str] = set()
        for product in resolved.given_products(animal.id):
            substances = product.substances
            drugs = {ref.drug_of(code) for code in substances}
            in_row = drugs & dosed
            repeated = in_row | (drugs & earlier)
            dosed |= drugs
            if product.route != "ORAL" or not by_mouth:
                continue
            if repeated:
                lines.append(
                    DoseLine(
                        animal.id,
                        product.id,
                        next(code for code in substances if ref.drug_of(code) in repeated),
                        None,
                        None,
                        None,
                        None,
                        None,
                        young,
                        False,
                        "DOUBLE_DOSE" if in_row else "GIVEN_EARLIER",
                    )
                )
                continue
            if len(substances) != 1:
                if substances:
                    lines.append(
                        DoseLine(
                            animal.id,
                            product.id,
                            None,
                            None,
                            None,
                            None,
                            None,
                            None,
                            young,
                            False,
                            "BY_LABEL",
                        )
                    )
                continue
            (substance,) = substances
            if ref.dose_rate(substance) is None:
                continue
            dilute = ref.needs_dilution(substance, age)
            if (
                substance == "albendazole"
                and animal.sex == "F"
                and (
                    age_at_last is None
                    or age_at_last >= ref.NO_ALBENDAZOLE_FEMALES_FROM_MONTHS
                    or animal.current_bucket == Bucket.QUARANTINE.value
                )
            ):
                lines.append(
                    DoseLine(
                        animal.id,
                        product.id,
                        substance,
                        None,
                        None,
                        None,
                        None,
                        None,
                        young,
                        False,
                        "NO_ALBENDAZOLE",
                    )
                )
                continue
            if weight is None or not ref.dose_weight_ok(
                substance, weight[1], dose_day, quarantine_since
            ):
                lines.append(
                    DoseLine(
                        animal.id,
                        product.id,
                        substance,
                        weight[0] if weight else None,
                        weight[1] if weight else None,
                        None,
                        None,
                        None,
                        young,
                        dilute,
                        "WEIGH_FIRST",
                    )
                )
                continue
            strength = checked_strength(product, substance)
            dose = ref.goat_dose(substance, strength, weight[0], own_weight_for_all=young)
            if dose is None:
                continue
            lines.append(
                DoseLine(
                    animal.id,
                    product.id,
                    substance,
                    weight[0],
                    weight[1],
                    dose.band_kg,
                    dose.mg,
                    dose.ml,
                    young,
                    dilute,
                    "NO_STRENGTH" if dose.ml is None else None,
                )
            )
    return lines


@dataclass(frozen=True)
class ProductDose:
    """The dose basis a given product's link stores (medicine-fu-01, pa-22
    part 4): what the medicine check showed, recomputed at save time."""

    weight_kg: Decimal
    weight_on: date
    band_kg: Decimal | None
    mg_per_kg: Decimal
    mg: Decimal
    ml: Decimal | None
    dilute: bool


def doses_from_lines(lines: Iterable[DoseLine]) -> dict[tuple[int, int], ProductDose]:
    """Each (animal, product) dose basis of the dose lines that dose: a line
    with a note other than NO_STRENGTH (WEIGH_FIRST, BY_LABEL, FROM_LIST,
    DOUBLE_DOSE, GIVEN_EARLIER, NO_ALBENDAZOLE) stores nothing, and a
    NO_STRENGTH line its mg without an ml (an ml rounded to 0 is none)."""
    out: dict[tuple[int, int], ProductDose] = {}
    for line in lines:
        if line.note not in (None, "NO_STRENGTH") or line.product_id is None:
            continue
        if line.substance is None or line.mg is None or line.weight_kg is None:
            continue
        rate = ref.dose_rate(line.substance)
        if rate is None or line.weight_date is None or line.mg <= 0:
            continue
        out[(line.animal_id, line.product_id)] = ProductDose(
            weight_kg=line.weight_kg,
            weight_on=line.weight_date,
            band_kg=line.band_kg,
            mg_per_kg=rate,
            mg=line.mg,
            ml=line.ml if line.ml is not None and line.ml > 0 else None,
            dilute=line.dilute,
        )
    return out


# ---------------------------------------------------------------------------
# The FMD carcass-blemish caution at a sale (CAL-BAKRID D, CAL-FMD)
# ---------------------------------------------------------------------------
async def fmd_blemish_dose(db: AsyncSession, farm_id: int, animal_id: int, on: date) -> date | None:
    """The latest live FMD dose day in the 60 days up to ``on``, counted from
    coalesce(dosed_on, date): seller doses and registered FMD vaccines (whose
    programmes filled the target) included."""
    dose_day = func.coalesce(HealthEvent.dosed_on, HealthEvent.date)
    rows = (
        await db.execute(
            select(
                HealthEvent.date,
                HealthEvent.dosed_on,
                HealthEvent.schedule_template_id,
                HealthEvent.schedule_template_name,
                HealthEvent.product_name,
                HealthEvent.disease_target,
            )
            .where(
                HealthEvent.farm_id == farm_id,
                HealthEvent.animal_id == animal_id,
                HealthEvent.type == HealthEventType.VACCINE.value,
                dose_day >= on - timedelta(days=ref.FMD_BLEMISH_SALE_CAUTION_DAYS),
                dose_day <= on,
                live_health_event(),
            )
            .order_by(dose_day.desc(), HealthEvent.id.desc())
            .limit(20)
        )
    ).all()
    if not rows:
        return None
    templates = list((await db.execute(select(VaccineTemplate))).scalars())
    names = {template.id: template.name for template in templates}
    for day, dosed_on, template_id, template_name, product, target in rows:
        programmes = record_programme_names(
            linked=names.get(template_id) if template_id is not None else None,
            event_type=HealthEventType.VACCINE.value,
            schedule_template_name=template_name,
            product_name=product,
            disease_target=target,
            programmes=templates,
            # A sale caution, not a dose credit: any recorded FMD dose, a
            # seller's uncarded one included, may have left a blemish.
            seller_unverified=False,
        )
        if ref.FMD_PROGRAMME in programmes:
            dosed: date = dosed_on or day
            return dosed
    return None


def fmd_caution_until(dose_day: date) -> date:
    return dose_day + timedelta(days=ref.FMD_BLEMISH_SALE_CAUTION_DAYS)


FMD_SALE_ADVISORY = "FMD vaccine on {dose}: the carcass may show an injection blemish until {until}"


async def sale_withdrawal_until(
    db: AsyncSession, farm_id: int, animal_id: int, on: date
) -> date | None:
    """The fence's date: the latest live withdrawal_until on or after ``on``."""
    found: date | None = (
        await db.execute(
            select(func.max(HealthEvent.withdrawal_until)).where(
                HealthEvent.farm_id == farm_id,
                HealthEvent.animal_id == animal_id,
                HealthEvent.withdrawal_until >= on,
                live_health_event(),
            )
        )
    ).scalar_one_or_none()
    return found


# ---------------------------------------------------------------------------
# The closantel dose history (tst-scores' cull list reads it)
# ---------------------------------------------------------------------------
async def closantel_dose_dates(
    db: AsyncSession, farm_id: int, animal_ids: Sequence[int], on: date
) -> dict[int, list[date]]:
    """Each goat's closantel dose days in the 365 days up to ``on``, from the
    stored substances of live records: every day of a course a dose
    (course_dose_days, as the yearly-limit caution counts them), seller
    doses included, rows that left closantel out excluded."""
    if not animal_ids:
        return {}
    first_day = func.coalesce(HealthEvent.dosed_on, HealthEvent.date)
    rows = (
        await db.execute(
            select(
                HealthEvent.animal_id,
                HealthEvent.date,
                HealthEvent.dosed_on,
                HealthEvent.course_days,
            )
            .where(
                HealthEvent.farm_id == farm_id,
                HealthEvent.animal_id.in_(sorted(set(animal_ids))),
                first_day
                > on - timedelta(days=ref.CLOSANTEL_DOSE_WINDOW_DAYS + ref.MAX_COURSE_DAYS),
                first_day <= on,
                HealthEvent.substances.has_key("closantel"),
                live_health_event(),
            )
            .order_by(HealthEvent.animal_id, first_day)
        )
    ).all()
    out: dict[int, list[date]] = {}
    window_start = on - timedelta(days=ref.CLOSANTEL_DOSE_WINDOW_DAYS - 1)
    for animal_id, day, dosed_on, course in rows:
        if animal_id is None:
            continue
        for dose_day in ref.course_dose_days(
            dosed_on or day, ref.last_dose_day(day, dosed_on, course)
        ):
            if window_start <= dose_day <= on:
                out.setdefault(int(animal_id), []).append(dose_day)
    return {animal_id: sorted(set(days)) for animal_id, days in out.items()}


# ---------------------------------------------------------------------------
# The product register (POST /api/health/medicines)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ProductDraft:
    name: str
    kind: str
    route: str | None
    composition: str | None
    ingredients: tuple[tuple[str, Decimal | None], ...]
    label_goat_meat_days: int | None
    label_longest_meat_days: int | None
    label_goat_nil_confirmed: bool
    programmes: tuple[str, ...]
    notes: str | None


async def create_medicine_product(
    db: AsyncSession, farm: Farm, user: User, draft: ProductDraft
) -> ProductFacts:
    """Register one product, refusing a banned ingredient (422
    PROHIBITED_MEDICINE, in the name or composition too, for every kind), a
    recognised but unticked ingredient of a medicine (422
    MEDICINE_CONTENTS_MISMATCH), a strength for a bolus, tablet, capsule,
    powder, granules or paste (ref.solid_dose_form: its label states none in
    mg per ml), a strength that agrees with none of the figures the
    composition (or, stating none, the name) states for its ingredient (422
    STRENGTH_MISMATCH: "3% w/v" is 30 mg per ml, never 3), a nil goat label
    not confirmed, a vaccine's programme that is not a seeded
    vaccine programme, a duplicate active name (409) and a full list (409,
    MAX_PRODUCTS_PER_FARM)."""
    scanned = ref.recognized_substances(draft.name, draft.composition)
    ticked = {code for code, _mg in draft.ingredients}
    banned = ref.prohibited_in((*scanned, *ticked))
    if banned:
        raise prohibited_refusal(banned)
    if draft.kind == "MEDICINE":
        if not draft.route or not (draft.composition or "").strip():
            raise _unprocessable(MEDICINE_INGREDIENTS_DETAIL)
        missing = [code for code in scanned if code not in ticked]
        if missing:
            raise ReasonedHTTPException(
                422,
                detail=MEDICINE_CONTENTS_MISMATCH_DETAIL.format(names=", ".join(missing)),
                reason=MEDICINE_CONTENTS_MISMATCH_REASON,
                params={"substances": missing},
            )
        # A strength must be the label's own figure when the composition (or,
        # stating none, the name) states one: a percentage typed as mg per ml
        # would show ten times the dose (1% w/v is 10 mg per ml). A bolus,
        # tablet or powder has none at all: its mg per unit or per gram typed
        # as mg per ml would show a dose in ml of a solid.
        codes = tuple(code for code, _mg in draft.ingredients)
        if any(strength is not None for _code, strength in draft.ingredients) and (
            ref.solid_dose_form(draft.name, draft.composition)
        ):
            raise _unprocessable(SOLID_STRENGTH_DETAIL)
        for code, strength in draft.ingredients:
            if strength is None:
                continue
            stated = ref.strength_contradiction(
                (draft.composition, draft.name), code, codes, strength
            )
            if stated:
                raise strength_refusal(code, strength, stated)
    elif draft.ingredients:
        raise _unprocessable(MEDICINE_INGREDIENTS_DETAIL)
    if draft.label_goat_meat_days == 0 and not draft.label_goat_nil_confirmed:
        raise _unprocessable(NIL_LABEL_DETAIL)
    if draft.programmes:
        if draft.kind != "VACCINE":
            raise _unprocessable(PROGRAMMES_DETAIL)
        seeded = set(
            (
                await db.execute(
                    select(VaccineTemplate.name).where(
                        VaccineTemplate.event_type == HealthEventType.VACCINE.value
                    )
                )
            ).scalars()
        )
        if not set(draft.programmes) <= seeded:
            raise _unprocessable(PROGRAMMES_DETAIL)
    active = (
        await db.execute(
            select(func.count(MedicineProduct.id)).where(
                MedicineProduct.farm_id == farm.id, MedicineProduct.archived_at.is_(None)
            )
        )
    ).scalar_one()
    if int(active) >= ref.MAX_PRODUCTS_PER_FARM:
        raise standing_quota(detail=PRODUCTS_FULL_DETAIL)
    duplicate = (
        await db.execute(
            select(MedicineProduct.id).where(
                MedicineProduct.farm_id == farm.id,
                MedicineProduct.archived_at.is_(None),
                MedicineProduct.name_key == _name_key(literal(draft.name, String)),
            )
        )
    ).first()
    if duplicate is not None:
        raise lifecycle_conflict(detail=DUPLICATE_PRODUCT_DETAIL)
    product = MedicineProduct(
        farm_id=farm.id,
        name=draft.name,
        kind=draft.kind,
        route=draft.route,
        composition=draft.composition,
        label_goat_meat_days=draft.label_goat_meat_days,
        label_longest_meat_days=draft.label_longest_meat_days,
        programmes=list(draft.programmes),
        notes=draft.notes,
        created_by_id=user.id,
    )
    # The key is the database's own expression of the name (the CHECK's).
    product.name_key = _name_key(literal(draft.name, String))
    db.add(product)
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError as exc:
        if "uq_medicine_products_farm_active_name" in str(exc.orig):
            raise lifecycle_conflict(detail=DUPLICATE_PRODUCT_DETAIL) from None
        raise
    for code, mg in draft.ingredients:
        db.add(
            MedicineProductSubstance(
                product_id=product.id, substance=code, farm_id=farm.id, mg_per_ml=mg
            )
        )
    await db.flush()
    (facts,) = await _product_facts(db, farm.id, MedicineProduct.id == product.id)
    return facts


async def archive_medicine_product(
    db: AsyncSession, farm: Farm, user: User, product_id: int
) -> ProductFacts | None:
    """Archive one active product; None when it is not this farm's (404).
    An archived product raises 409. Saved records keep their dates."""
    product = (
        await db.execute(
            select(MedicineProduct)
            .where(MedicineProduct.farm_id == farm.id, MedicineProduct.id == product_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if product is None:
        return None
    if product.archived_at is not None:
        raise lifecycle_conflict(detail=PRODUCT_ARCHIVED_DETAIL)
    product.archived_at = utcnow()
    product.archived_by_id = user.id
    await db.flush()
    (facts,) = await _product_facts(db, farm.id, MedicineProduct.id == product.id)
    return facts


async def list_medicine_products(
    db: AsyncSession, farm_id: int, *, include_archived: bool
) -> list[ProductFacts]:
    condition = (
        MedicineProduct.id.is_not(None)
        if include_archived
        else MedicineProduct.archived_at.is_(None)
    )
    products = await _product_facts(db, farm_id, condition)
    return sorted(
        products, key=lambda product: (product.archived, product.name.casefold(), product.id)
    )


def label_longest_exceeds_hold(product: ProductFacts) -> bool:
    """A long-acting nudge: the label holds some species longer than the
    hold the goat rule gives (ask the vet whether goats need longer)."""
    hold = product.withdrawal()
    longest = product.label_longest_meat_days
    return longest is not None and (hold is None or longest > hold.days)


# ---------------------------------------------------------------------------
# The record's links and the event lists' products
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class EventProduct:
    product_id: int
    name: str
    position: int
    given: bool
    # medicine-fu-01: the dose basis stored when the record was saved.
    dose: ProductDose | None = None


async def event_products(
    db: AsyncSession, farm_id: int, event_ids: Sequence[int]
) -> dict[int, list[EventProduct]]:
    """Each record's linked products, in position order, with the dose basis
    stored for each (medicine-fu-01): one IN statement whatever the list's
    length (an empty list still runs it, so a page's statement count never
    depends on how many records it shows)."""
    rows = (
        await db.execute(
            select(
                HealthEventProduct.health_event_id,
                HealthEventProduct.product_id,
                MedicineProduct.name,
                HealthEventProduct.position,
                HealthEventProduct.given,
                HealthEventProduct.dose_weight_kg,
                HealthEventProduct.dose_weight_on,
                HealthEventProduct.dose_band_kg,
                HealthEventProduct.dose_mg_per_kg,
                HealthEventProduct.dose_mg,
                HealthEventProduct.dose_ml,
                HealthEventProduct.dose_dilute,
            )
            .join(
                MedicineProduct,
                and_(
                    MedicineProduct.farm_id == HealthEventProduct.farm_id,
                    MedicineProduct.id == HealthEventProduct.product_id,
                ),
            )
            .where(
                HealthEventProduct.farm_id == farm_id,
                HealthEventProduct.health_event_id.in_(sorted(set(event_ids))),
            )
            .order_by(HealthEventProduct.health_event_id, HealthEventProduct.position)
        )
    ).all()
    out: dict[int, list[EventProduct]] = {}
    for (
        event_id,
        product_id,
        name,
        position,
        given,
        weight_kg,
        weight_on,
        band_kg,
        mg_per_kg,
        mg,
        ml,
        dilute,
    ) in rows:
        dose = (
            ProductDose(
                weight_kg=weight_kg,
                weight_on=weight_on,
                band_kg=band_kg,
                mg_per_kg=mg_per_kg,
                mg=mg,
                ml=ml,
                dilute=bool(dilute),
            )
            if weight_kg is not None and weight_on is not None and mg is not None
            else None
        )
        out.setdefault(int(event_id), []).append(
            EventProduct(int(product_id), str(name), int(position), bool(given), dose)
        )
    return out


async def active_animals(db: AsyncSession, farm_id: int, animal_ids: Sequence[int]) -> list[Animal]:
    """This farm's ACTIVE animals among ``animal_ids``, by id."""
    if not animal_ids:
        return []
    return list(
        (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == farm_id,
                    Animal.id.in_(sorted(set(animal_ids))),
                    Animal.status == AnimalStatus.ACTIVE.value,
                )
                .order_by(Animal.id)
            )
        ).scalars()
    )
