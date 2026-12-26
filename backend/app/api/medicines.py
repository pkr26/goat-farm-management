"""The farm's medicine register (medicine-register).

GET /api/health/medicines (health.view): the farm's products, each with the
hold a record linking it gets, and the reference the Medicines page states.
POST /api/health/medicines (health.manage, idempotent): register a product
from its label. POST /api/health/medicines/{id}/archive: a product is never
edited; a wrong entry is archived and entered again. Records already saved
keep their dates.
"""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from ..deps import CurrentFarm, CurrentUser, DbSession, require_perm
from ..models import medicine_reference as ref
from ..schemas.common import COMMON_ERROR_RESPONSES, MAX_INT32_ID
from ..schemas.medicines import (
    MedicineArchiveIn,
    MedicineHoldOut,
    MedicineIngredientOut,
    MedicinePairRefOut,
    MedicineProductIn,
    MedicineProductOut,
    MedicineRegisterOut,
    MedicineRulesOut,
    MedicineSubstanceOut,
)
from ..schemas.tick_checks import TickDrugOut, TickFailureOut
from ..services import IdempotencyKey, execute_idempotent
from ..services.medicines import (
    ProductDraft,
    ProductFacts,
    archive_medicine_product,
    create_medicine_product,
    label_longest_exceeds_hold,
    list_medicine_products,
)
from ..services.tick_checks import farm_tick_failures, tick_drug_of

router = APIRouter(
    prefix="/api/health/medicines", tags=["health"], responses=COMMON_ERROR_RESPONSES
)

VIEW = Annotated[set[str], Depends(require_perm("health.view"))]
MANAGE = Annotated[set[str], Depends(require_perm("health.manage"))]


def product_out(product: ProductFacts) -> MedicineProductOut:
    hold = product.withdrawal()
    return MedicineProductOut(
        id=product.id,
        name=product.name,
        kind=product.kind,  # type: ignore[arg-type]
        route=product.route,  # type: ignore[arg-type]
        composition=product.composition,
        ingredients=[
            MedicineIngredientOut(substance=code, mg_per_ml=float(mg) if mg is not None else None)
            for code, mg in product.ingredients
        ],
        label_goat_meat_days=product.label_goat_meat_days,
        label_longest_meat_days=product.label_longest_meat_days,
        programmes=list(product.programmes),
        notes=product.notes,
        archived=product.archived,
        substances=list(product.substances),
        classes=sorted(ref.classes_of(product.substances)),
        hold=(
            MedicineHoldOut(days=hold.days, rule=hold.rule, source_substance=hold.source_substance)
            if hold is not None
            else None
        ),
        label_longest_exceeds_hold=label_longest_exceeds_hold(product),
    )


def _weighed_by(code: str) -> str | None:
    if ref.dose_rate(code) is None:
        return None
    if code in ref.DRENCH_BAND_SUBSTANCES:
        return "BAND"
    if code in ref.NEVER_ABOVE_SUBSTANCES:
        return "OWN_NEVER_ABOVE"
    return "OWN"


def reference_substances() -> list[MedicineSubstanceOut]:
    out: list[MedicineSubstanceOut] = []
    for item in ref.SUBSTANCES:
        rate = ref.dose_rate(item.code)
        out.append(
            MedicineSubstanceOut(
                code=item.code,
                classes=list(item.classes),
                prohibited=item.code in ref.PROHIBITED_FOOD_ANIMAL_SUBSTANCES,
                withdrawal_days={
                    (route or "ANY"): days
                    for (code, route), days in ref.MEDICINE_MEAT_WITHDRAWAL_DAYS.items()
                    if code == item.code
                },
                dose_mg_per_kg=float(rate) if rate is not None else None,
                weighed_by=_weighed_by(item.code),  # type: ignore[arg-type]
                # medicine-fu-01: the AMEG category, whether a record needs
                # the vet's prescription (a refused drug is never given), and
                # the goat withdrawal floors.
                importance=item.importance,
                prescription=(
                    item.code in ref.PAPERWORK_SUBSTANCES
                    and item.code not in ref.PROHIBITED_FOOD_ANIMAL_SUBSTANCES
                ),
                floor_days={
                    (route or "ANY"): days
                    for (code, route), days in ref.GOAT_WITHDRAWAL_FLOOR_DAYS.items()
                    if code == item.code
                },
            )
        )
    return out


def reference_rules() -> MedicineRulesOut:
    return MedicineRulesOut(
        default_withdrawal_days=ref.DEFAULT_MEAT_WITHDRAWAL_DAYS,
        off_label_factor=float(ref.OFF_LABEL_WITHDRAWAL_FACTOR),
        unregistered_min_withdrawal_days=ref.UNREGISTERED_MIN_WITHDRAWAL_DAYS,
        anti_coccidial_unknown_hold_days=ref.ANTI_COCCIDIAL_UNKNOWN_HOLD_DAYS,
        prohibited_given_hold_days=ref.PROHIBITED_GIVEN_HOLD_DAYS,
        fmd_blemish_caution_days=ref.FMD_BLEMISH_SALE_CAUTION_DAYS,
        salicylanilide_repeat_min_days=ref.SALICYLANILIDE_REPEAT_MIN_DAYS,
        closantel_max_doses_per_year=ref.CLOSANTEL_MAX_DOSES_PER_GOAT_PER_YEAR,
        no_albendazole_females_from_months=ref.NO_ALBENDAZOLE_FEMALES_FROM_MONTHS,
        no_levamisole_from_gestation_day=ref.NO_LEVAMISOLE_FROM_GESTATION_DAY,
        toltrazuril_manure_separate_days=ref.TOLTRAZURIL_MANURE_SEPARATE_DAYS,
        toltrazuril_manure_same_plot_years=ref.TOLTRAZURIL_MANURE_SAME_PLOT_YEARS,
        drench_weight_band_kg=ref.DRENCH_WEIGHT_BAND_KG,
        test_dip_min_goats=ref.TEST_DIP_MIN_GOATS,
        test_dip_max_goats=ref.TEST_DIP_MAX_GOATS,
        young_kid_own_weight_max_age_months=ref.YOUNG_KID_OWN_WEIGHT_MAX_AGE_MONTHS,
        max_course_days=ref.MAX_COURSE_DAYS,
        max_products_per_record=ref.MAX_PRODUCTS_PER_RECORD,
    )


@router.get("")
async def medicine_register(
    db: DbSession,
    farm: CurrentFarm,
    _perms: VIEW,
    include_archived: Annotated[bool, Query()] = False,
) -> MedicineRegisterOut:
    """The farm's products (active first, then archived when asked) with the
    hold each gives, and the register's reference: substances with their
    classes, goat-table withdrawals and doses, the rule constants and the
    routine drench pairs; medicine-fu-01: each antibiotic's AMEG category,
    the substances a record gives only on the vet's prescription, the goat
    withdrawal floors, and the farm's tick drug with its failures."""
    products = await list_medicine_products(db, farm.id, include_archived=include_archived)
    failures = await farm_tick_failures(db, farm.id)
    return MedicineRegisterOut(
        products=[product_out(product) for product in products],
        substances=reference_substances(),
        rules=reference_rules(),
        pairs=[
            MedicinePairRefOut(pair=pair, substances=list(codes))
            for pair, codes in ref.ROUTINE_DRENCH_PAIRS.items()
        ],
        scours_pair_alternatives=list(ref.SCOURS_PAIR_ALTERNATIVES),
        tick_drug=TickDrugOut(
            drug=tick_drug_of(failures),
            failures=[
                TickFailureOut(
                    cls=item.cls, substance=item.substance, on=item.on, check_id=item.check_id
                )
                for item in failures.values()
            ],
        ),
    )


@router.post("", status_code=201)
async def register_medicine(
    payload: MedicineProductIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    _perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> MedicineProductOut:
    """Register one product from its label. Refused: a banned ingredient in
    the ticked ingredients, the name or the composition (422
    PROHIBITED_MEDICINE), a recognised ingredient of a medicine left unticked
    (422 MEDICINE_CONTENTS_MISMATCH), a strength (mg per ml) that agrees with
    none of the figures the composition (or, stating none, the name) states
    for its ingredient (422 STRENGTH_MISMATCH: 3% w/v is 30 mg per ml), a
    goat label of 0 without label_goat_nil_confirmed, a vaccine programme
    that is not one of the farm's vaccine programmes, an active product of
    the same name (409) and a full list (409)."""

    async def mutate() -> MedicineProductOut:
        draft = ProductDraft(
            name=payload.name,
            kind=payload.kind,
            route=payload.route,
            composition=payload.composition or None,
            ingredients=tuple(
                (
                    item.substance,
                    Decimal(str(item.mg_per_ml)) if item.mg_per_ml is not None else None,
                )
                for item in payload.ingredients
            ),
            label_goat_meat_days=payload.label_goat_meat_days,
            label_longest_meat_days=payload.label_longest_meat_days,
            label_goat_nil_confirmed=payload.label_goat_nil_confirmed,
            programmes=tuple(payload.programmes),
            notes=payload.notes or None,
        )
        return product_out(await create_medicine_product(db, farm, user, draft))

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/health/medicines",
        payload=payload,
        path_identity={},
        success_status=201,
        response_type=MedicineProductOut,
        mutate=mutate,
    )


@router.post("/{product_id}/archive")
async def archive_medicine(
    product_id: int,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    _perms: MANAGE,
    idempotency_key: IdempotencyKey = None,
) -> MedicineProductOut:
    """Archive one active product (409 when already archived; 404 when it is
    not this farm's). It can no longer be picked; records keep their links."""
    if not 1 <= product_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail="Medicine not found")

    async def mutate() -> MedicineProductOut:
        archived = await archive_medicine_product(db, farm, user, product_id)
        if archived is None:
            raise HTTPException(status_code=404, detail="Medicine not found")
        return product_out(archived)

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/health/medicines/{product_id}/archive",
        payload=MedicineArchiveIn(),
        path_identity={"product_id": product_id},
        success_status=200,
        response_type=MedicineProductOut,
        mutate=mutate,
    )
