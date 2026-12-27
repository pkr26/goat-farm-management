"""Seed reference data (per SPEC "Seed data"): bucket definitions, TMR feed
recipes with lines, vaccination schedule templates. Feed inventory rows and
RBAC role presets are seeded per farm on farm creation. All idempotent."""

import json
import logging
from collections.abc import Iterable
from datetime import datetime
from typing import Any, NamedTuple

from sqlalchemy import String, and_, column, func, literal, or_, select, text, true, tuple_, values
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .models import (
    Bucket,
    BucketDefinition,
    Farm,
    FarmMembership,
    FeedInventory,
    FeedRecipe,
    FeedRecipeLine,
    HealthEventType,
    IngredientCategory,
    PrecreditRule,
    ProgrammeTier,
    Role,
    Task,
    TaskStatus,
    VaccineTemplate,
)
from .models.feed_rules import (
    AMMONIUM_CHLORIDE_INGREDIENT,
    GOAT_BUCKET_KG_PER_HEAD,
    LIMESTONE_INGREDIENT,
    MINERAL_MIX_INGREDIENT,
    SALT_INGREDIENT,
)
from .models.species import GOAT_PROFILE
from .permissions import (
    ROLE_PRESETS,
    TASK_CATEGORY_ROLE_MAP,
    TASK_ROLE_CODES,
    preset_codes,
    task_role_codes,
)

logger = logging.getLogger("goatfarm.seed")

WET = IngredientCategory.ROUGHAGE_WET.value
DRY = IngredientCategory.ROUGHAGE_DRY.value
CONC = IngredientCategory.CONCENTRATE.value

GREEN = "Super Napier green fodder"
DRY_STOVER = "Dry jowar stover"
_MIN_BREEDING_AGE_MONTHS = GOAT_PROFILE.min_breeding_age_months
_MIN_BREEDING_WEIGHT_KG = f"{GOAT_PROFILE.min_breeding_weight_kg:g}"
_LAST_GROWER_AGE_MONTHS = _MIN_BREEDING_AGE_MONTHS - 1

# ---------------------------------------------------------------------------
# Bucket definitions — one row per lifecycle stage code. The last field is
# the per-head daily ration in kg AS FED of the bucket's primary recipe,
# sized on dry matter: reference body weight x dry-matter intake % / the
# recipe's dry-matter fraction (models.feed_rules). Existing databases get
# changed values only through an explicit, guarded data migration.
# ---------------------------------------------------------------------------
BUCKET_DEFINITIONS: list[tuple[Bucket, str, str, str, float]] = [
    (
        Bucket.QUARANTINE,
        "Quarantine Ward",
        "Newly purchased animals",
        # decision-7-extras: the release sends each animal by sex (animals-01);
        # existing databases get this text from the guarded a9c1e3f5b7d2.
        "45-day protocol complete → females to FOUNDATION, males to MALE_KIDS "
        "(pregnant does to their pregnancy pen)",
        # kg AS FED of the 75:25 mix sized on dry matter: a 25 kg arrival x
        # 3.0% BW DMI = 0.75 kg DM / 0.6015 (the mix's DM) = 1.25 kg. Below
        # this, newly transported animals under-eat through the immunity-
        # critical 45 days. Days 1-3 (dry stover only) get the same dry
        # matter as 0.85 kg of stover. Every rate below follows the same
        # formula (models.feed_rules.GOAT_BUCKET_KG_PER_HEAD).
        GOAT_BUCKET_KG_PER_HEAD[Bucket.QUARANTINE.value],
    ),
    (
        Bucket.FOUNDATION,
        "Foundation / Grow-out",
        f"Purchased doelings 6–7 mo; own female kids 2–{_LAST_GROWER_AGE_MONTHS} mo",
        f"Breeding-ready (≥{_MIN_BREEDING_AGE_MONTHS} mo, ≥{_MIN_BREEDING_WEIGHT_KG} kg) → BREEDING",
        # 20 kg grower x 3.5% / 0.6612 (60:40 DM)
        GOAT_BUCKET_KG_PER_HEAD[Bucket.FOUNDATION.value],
    ),
    (
        Bucket.BREEDING,
        "Breeding Bucket",
        "Does ready to conceive; 1 buck per 20 does (enforced: a sire is refused his 21st open service)",
        "Ultrasound-confirmed pregnant (day 30–35) → PREGNANCY_EARLY",
        # 30 kg doe x 3.0% / 0.6015 (75:25 DM)
        GOAT_BUCKET_KG_PER_HEAD[Bucket.BREEDING.value],
    ),
    (
        Bucket.PREGNANCY_EARLY,
        "Pregnancy A (day 35–100)",
        "Confirmed pregnant does; maintenance feed, do NOT overfeed",
        "Day 100 → PREGNANCY_LATE",
        # 32 kg x 3.0% / 0.6015
        GOAT_BUCKET_KG_PER_HEAD[Bucket.PREGNANCY_EARLY.value],
    ),
    (
        Bucket.PREGNANCY_LATE,
        "Pregnancy B (day 100–135)",
        "Late gestation; 60/40 feed",
        "Day ~135 (2 weeks before due) → DELIVERY",
        # 34 kg x 3.5% / 0.6612
        GOAT_BUCKET_KG_PER_HEAD[Bucket.PREGNANCY_LATE.value],
    ),
    (
        Bucket.DELIVERY,
        "Delivery Ward",
        "Final ~2 weeks of pregnancy (move generated at day ~135)",
        "Kidding recorded → RECOVERY (same day)",
        # 35 kg x 3.5% / 0.6612 (still pregnancy, not yet lactation)
        GOAT_BUCKET_KG_PER_HEAD[Bucket.DELIVERY.value],
    ),
    (
        Bucket.RECOVERY,
        "Recovery Ward",
        "Doe + kids together, 2 months (until weaning day 60); the per-head rate is per doe — unweaned kids are planned on the CREEP line",
        "Kids weaned day 60 → doe RESTING; kids to MALE/FEMALE_KIDS",
        # 31 kg doe x 4.0% (lactation) / 0.6612
        GOAT_BUCKET_KG_PER_HEAD[Bucket.RECOVERY.value],
    ),
    (
        Bucket.RESTING,
        "Resting / Dry-off + Flush",
        "Post-weaning does, ~30 days (dry-off then flush)",
        "After ~30 days → BREEDING",
        # 30 kg x 3.0% / 0.6015; the day-10+ flush gets the same DM (1.45 kg)
        GOAT_BUCKET_KG_PER_HEAD[Bucket.RESTING.value],
    ),
    (
        Bucket.MALE_KIDS,
        "Male Kids Growing",
        "Male kids 2–8/9 months (frame-builder then fattening)",
        "Sold at 8–9 months, 24–28 kg",
        # 17 kg x 3.5% / 0.7010 (50:50 DM); days 61-90 on 60:40 get 0.90 kg
        GOAT_BUCKET_KG_PER_HEAD[Bucket.MALE_KIDS.value],
    ),
    (
        Bucket.FEMALE_KIDS,
        "Female Kids Growing",
        f"Female kids 2–{_LAST_GROWER_AGE_MONTHS} months; 60/40 mix steady",
        f"Breeding-ready (≥{_MIN_BREEDING_AGE_MONTHS} mo, ≥{_MIN_BREEDING_WEIGHT_KG} kg) → BREEDING",
        # 14 kg x 3.5% / 0.6612
        GOAT_BUCKET_KG_PER_HEAD[Bucket.FEMALE_KIDS.value],
    ),
]

# (code, name, description, lines=[(ingredient, kg_per_100kg, category)])
# Urinary-stone (calculi) safety (feeding-03): maize, DDGS, mustard cake and
# rice bran are rich in phosphorus and poor in calcium, so every TMR carries
# salt; FATTENING, LACTATING, FLUSH and the creep feed also carry feed-grade
# limestone (MAINTENANCE_75_25 has none yet: its limestone awaits the vet's
# sign-off), and only the male finisher carries ammonium chloride.
# Book-value Ca:P with the conservative Ca 20 / P 12 mineral mix
# (models.feed_rules.recipe_minerals; floors in RECIPE_MIN_CA_P): FATTENING
# 2.2, LACTATING 1.8, FLUSH 1.5, CREEP 1.6. Ammonium chloride stays out of
# LACTATING (late-pregnant and nursing does) and every other doe or kid
# ration. The additives replace concentrate kg for kg, so each recipe keeps
# its roughage:concentrate split and dry matter. Pending vet sign-off and a
# feed-lab Ca + P test. Existing databases change only through the guarded
# data migration d3f5a7c9e1b2.
FEED_RECIPES: list[tuple[str, str, str, list[tuple[str, float, str]]]] = [
    (
        "FATTENING_50_50",
        "Fattening 50:50",
        "Male kids day 91 → sale (50% roughage / 50% concentrate)",
        [
            (GREEN, 30, WET),
            (DRY_STOVER, 20, DRY),
            ("Crushed maize", 23, CONC),
            ("Maize DDGS", 5, CONC),
            ("Soya DOC", 10, CONC),
            ("Mustard DOC", 7.5, CONC),
            (MINERAL_MIX_INGREDIENT, 1.5, CONC),
            (LIMESTONE_INGREDIENT, 1.5, CONC),
            (SALT_INGREDIENT, 1.0, CONC),
            # About 250 mg/kg body weight a day at the planned intake; males only.
            (AMMONIUM_CHLORIDE_INGREDIENT, 0.5, CONC),
        ],
    ),
    (
        "LACTATING_60_40",
        "Lactating 60:40",
        "Lactating does, growing doelings, frame-builder kids day 61–90",
        [
            (GREEN, 36, WET),
            (DRY_STOVER, 24, DRY),
            ("Crushed maize", 14, CONC),
            ("Maize DDGS", 4.8, CONC),
            ("Soya DOC", 6, CONC),
            ("Mustard DOC", 10, CONC),
            ("DORB", 2, CONC),
            (MINERAL_MIX_INGREDIENT, 1.2, CONC),
            (LIMESTONE_INGREDIENT, 1.0, CONC),
            (SALT_INGREDIENT, 1.0, CONC),
        ],
    ),
    (
        "MAINTENANCE_75_25",
        "Maintenance 75:25",
        "Resting dry-off, breeding, early pregnancy, dry bucks",
        [
            (GREEN, 45, WET),
            (DRY_STOVER, 30, DRY),
            ("Crushed maize", 7.5, CONC),
            ("Maize DDGS", 2.5, CONC),
            ("Soya DOC", 3, CONC),
            ("Mustard DOC", 3.75, CONC),
            ("DORB", 5.25, CONC),
            (MINERAL_MIX_INGREDIENT, 2.0, CONC),
            (SALT_INGREDIENT, 1.0, CONC),
        ],
    ),
    (
        "FLUSH_70_30",
        "Flush 70:30",
        "3–4 weeks pre-breeding flush; resting does days ~10–30",
        [
            (GREEN, 42, WET),
            (DRY_STOVER, 28, DRY),
            ("Crushed maize", 10.5, CONC),
            ("Maize DDGS", 4.5, CONC),
            ("Soya DOC", 4.5, CONC),
            ("Mustard DOC", 4.5, CONC),
            ("DORB", 3.6, CONC),
            (MINERAL_MIX_INGREDIENT, 0.9, CONC),
            (LIMESTONE_INGREDIENT, 0.5, CONC),
            (SALT_INGREDIENT, 1.0, CONC),
        ],
    ),
    (
        "CREEP",
        "Creep feed",
        "Kids weeks 2–8, dry concentrate only (approx 60/30/10 + mineral)",
        [
            ("Crushed maize", 59, CONC),
            ("Soya DOC", 30, CONC),
            ("Maize DDGS", 8, CONC),
            (MINERAL_MIX_INGREDIENT, 1, CONC),
            (LIMESTONE_INGREDIENT, 1.5, CONC),
            (SALT_INGREDIENT, 0.5, CONC),
        ],
    ),
]

# (name, first_dose_age_months, booster_weeks, repeat_months, timing_note).
# health-07: the values of the owner's research register of 18 December 2026
# (docs/clinical-decisions-2026-12.md: Q3, Q5, Q6, Q17, CAL-FMD, CAL-GOAT-POX,
# H07-VALUES). An installed database gets them from migration a7c9e1b3d5f8,
# which rewrites a row only while it still holds the earlier seeded values.
# herd-vaccines-01-cadence (pa-23 part 1, register Q5): every note of a
# vaccine the crew gives carries 'a new needle for every goat' (the IIL
# labels' fresh sterile needle for every goat); the HS note names the
# register's triggers; each note fits models.health.TIMING_NOTE_MAX_LENGTH
# (500). Migration c9e1a3b5d7f0 rewrites the installed notes, again only
# where a row still holds the earlier seeded note.
VACCINE_TEMPLATES: list[tuple[str, float | None, float | None, float | None, str]] = [
    # FMD at 4 months (IIL's leaflets, IVRI, NADCP; the earlier comment's
    # "TNAU" schedule is Tamil Nadu's), booster 4 weeks later whatever goat
    # vaccine is bought (with an oil vaccine that booster is farm protocol),
    # then 6-monthly like NADCP's rounds (register Q6, CAL-FMD).
    (
        "FMD",
        4,
        4,
        6,
        "Kids at 4 months with PPR and Goat Pox, booster 4 weeks later; then every 6 months "
        "(1 March, 1 September). 1 ml deep into the neck muscle; goat vaccine kept at 2–8 °C, "
        "never frozen; a new needle for every goat.",
    ),
    # Live vaccine: one dose at 4 months is the course (maternal antibody
    # falls below protective by the 4th month, IVRI 2012); a first dose under
    # 6 months is repeated at 7 months, never in June-September (register Q6,
    # Q17; dated-repeats-and-young-stock-guards); adults every 3 years (ICAR:
    # immunity for three years; register Q17).
    (
        "PPR",
        4,
        None,
        36,
        "Live vaccine. Kids at 4 months with Goat Pox (other side of the neck); again at 7 "
        "months if the first was under 6 months, never June-September. Adults every 3 years. "
        "1 ml under the skin; mix with its chilled diluent on site, keep on ice, use within 1 "
        "hour; a new needle for every goat. Record every camp dose.",
    ),
    # Kids of protected does at 2 months: the farm creep-feeds concentrate
    # from day 14 and weans onto 60:40 at day 60 (register Q6); booster 4 weeks.
    # The farm protocol's dated repeats for the growing stock on concentrate
    # (register KNOWN-GAP, CAL-ET-HS; dated-repeats-and-young-stock-guards):
    # meat males 3 months after the course, then every 4; young females in
    # the kid and foundation pens every 4. A kid of an unprotected doe (day 7
    # and day 35) is dosed again in the month it turns 2 months (R30).
    (
        "Enterotoxaemia (ET)",
        2,
        4,
        12,
        "Kids at 2 months, booster 4 weeks later (kids of a doe with no ET before kidding: "
        "first week, 4 weeks later, again at 2 months). Meat males 3 months on, then every 4; "
        "females in the kid and foundation pens every 4. Herd round in May. 2 ml under the "
        "skin of the neck, from the ET + TT vial; a new needle for every goat.",
    ),
    # Conditional (register Q5): off unless the farm's own conditions hold.
    (
        "Haemorrhagic Septicaemia (HS)",
        4,
        4,
        12,
        "Conditional, off unless enabled: cattle, buffalo or sheep-flock contact; the farm's "
        "village on the AHD's HS list, or the AHD vaccinating goats against HS there; HS "
        "(P. multocida type B or E) lab-confirmed in goats or sheep in Nizamabad, Nirmal, "
        "Jagtial, Kamareddy or Nanded, or found at a post-mortem on the farm. Then 4 months, "
        "booster 4 weeks, yearly in May; a new needle for every goat.",
    ),
    # Live Uttarkashi-strain vaccine: one valid dose is the course, no
    # booster (IVRI 2025 "Not required"; register Q3); adults every 3 years,
    # explicitly off the yearly label (CAL-GOAT-POX).
    (
        "Goat Pox",
        4,
        None,
        36,
        "Live vaccine (Uttarkashi strain). Kids at 4 months with PPR (other side of neck); "
        "again at 7 months if first dosed under 6 months, never June-September. Adults every "
        "3 years. 1 ml under the skin; mix with its chilled diluent on site, keep on ice, use "
        "within 1 hour; a new needle for every goat. Never to a doe that may be in kid.",
    ),
    (
        "Black Quarter",
        6,
        None,
        12,
        "Advisory only: a cattle and sheep disease, seldom of goats. Not given on this farm.",
    ),
    (
        "Johne's Disease",
        6,
        None,
        12,
        "Advisory only: screened for and culled, not vaccinated.",
    ),
    (
        "Anthrax",
        6,
        None,
        12,
        "Conditional: only when the AHD vaccinates the village or mandal, or anthrax is "
        "confirmed within 5 km. AHD or vet only; 0.5 ml under the skin of the tail; never to a "
        "pregnant doe or within 3 weeks of slaughter; no antibiotics 7–10 days either side; a "
        "new needle for every goat.",
    ),
    # ORF (contagious ecthyma) is deliberately NOT in the default calendar:
    # Indian practice (TNAU) does not vaccinate for sore mouth; control is
    # outbreak-driven under veterinary direction. CCPP's first-dose age is a
    # placeholder until a licensed vaccine's label sets it (register Q5).
    (
        "CCPP",
        3,
        None,
        12,
        "Conditional: only once a lab (PCR) confirms the CCPP germ nearby and a licensed "
        "vaccine matching it is sold. No CCPP vaccine is licensed in India.",
    ),
    (
        "Tetanus (TT)",
        3,
        None,
        12,
        "Triggered: after a deep wound, surgery or a hard kidding, when the last tetanus dose "
        "(ET + TT counts) is over 6 months old. A new needle for every goat.",
    ),
    (
        "ET + TT pre-kidding",
        None,
        None,
        None,
        "4–6 weeks before kidding; two doses 15 days apart; each pregnancy; a new needle for "
        "every goat",
    ),
    # Treated by test, not by calendar (register Q8, CAL-DEWORMING): no repeat
    # interval, and the herd deworming round's age gate is this age.
    (
        "Deworming",
        2,
        None,
        None,
        "By test, not by calendar: drench only the goats an eyelid (FAMACHA) or dung check "
        "picks out, from 2 months of age. No albendazole for females 6 months or older: give "
        "fenbendazole with closantel or levamisole.",
    ),
    # A TREATMENT, recorded as one, for a kid of 1-6 months (max age below).
    (
        "Anti-coccidial drench",
        1,
        None,
        None,
        "Not a calendar dose: a kid 3 weeks–6 months with watery or bloody scours, or its pen "
        "once a case is confirmed. Toltrazuril 20 mg/kg once (up to 6 weeks and 20 kg), else "
        "amprolium 50 mg/kg daily for 5 days.",
    ),
]


# herd-vaccines-01-cadence (pa-23 part 1): the seeded vaccines the crew never
# injects on this farm, so their notes carry no needle rule; every other
# VACCINE-type note does (tests/test_herd_vaccines_01_docs.py):
# - Black Quarter: advisory only, a cattle and sheep disease, not given here;
# - Johne's Disease: advisory only, screened for and culled, not vaccinated;
# - CCPP: no CCPP vaccine is licensed in India (register Q5); a note that
#   describes one (herd-vaccines-02-conditional) leaves this set.
NO_FARM_INJECTION: frozenset[str] = frozenset({"Black Quarter", "Johne's Disease", "CCPP"})


class ProgrammeMetadata(NamedTuple):
    """health-07: a seeded programme's tier, upper age, event type, herd-round
    credit rule and juvenile repeat (vaccine_templates columns of the same
    names; register H07-TIERS, H07-VALUES, Q1, Q17)."""

    programme_tier: str
    max_age_months: float | None
    event_type: str
    precredit_rule: str | None
    juvenile_revaccination: bool


_CORE = ProgrammeTier.CORE.value
_CONDITIONAL = ProgrammeTier.CONDITIONAL.value
_TRIGGERED = ProgrammeTier.TRIGGERED.value
_ADVISORY = ProgrammeTier.ADVISORY.value
_VACCINE = HealthEventType.VACCINE.value
_REACH = PrecreditRule.REACH.value

# Keyed by VACCINE_TEMPLATES' names (tests/test_health_07_programme_tiers.py
# holds the two lists to the same names).
VACCINE_TEMPLATE_METADATA: dict[str, ProgrammeMetadata] = {
    "FMD": ProgrammeMetadata(_CORE, None, _VACCINE, _REACH, False),
    "PPR": ProgrammeMetadata(_CORE, None, _VACCINE, _REACH, True),
    "Enterotoxaemia (ET)": ProgrammeMetadata(_CORE, None, _VACCINE, _REACH, False),
    "Haemorrhagic Septicaemia (HS)": ProgrammeMetadata(_CONDITIONAL, None, _VACCINE, _REACH, False),
    "Goat Pox": ProgrammeMetadata(_CORE, None, _VACCINE, _REACH, True),
    "Black Quarter": ProgrammeMetadata(_ADVISORY, None, _VACCINE, None, False),
    "Johne's Disease": ProgrammeMetadata(_ADVISORY, None, _VACCINE, None, False),
    "Anthrax": ProgrammeMetadata(_CONDITIONAL, None, _VACCINE, _REACH, False),
    "CCPP": ProgrammeMetadata(_CONDITIONAL, None, _VACCINE, _REACH, False),
    "Tetanus (TT)": ProgrammeMetadata(_TRIGGERED, None, _VACCINE, None, False),
    "ET + TT pre-kidding": ProgrammeMetadata(_CORE, None, _VACCINE, None, False),
    "Deworming": ProgrammeMetadata(
        _TRIGGERED, None, HealthEventType.DEWORMING.value, PrecreditRule.NONE.value, False
    ),
    "Anti-coccidial drench": ProgrammeMetadata(
        _TRIGGERED, 6, HealthEventType.TREATMENT.value, None, False
    ),
}

# (ingredient, category)
FARM_INGREDIENTS: list[tuple[str, str]] = [
    (GREEN, WET),
    (DRY_STOVER, DRY),
    ("Groundnut haulms", DRY),
    ("Crushed maize", CONC),
    ("Maize DDGS", CONC),
    ("Soya DOC", CONC),
    ("Mustard DOC", CONC),
    ("DORB", CONC),
    (MINERAL_MIX_INGREDIENT, CONC),
    (SALT_INGREDIENT, CONC),
    # feeding-03 additives. A farm created before them gets both rows from
    # the post-readiness legacy repair at 0 kg, so mixing a recipe that
    # needs them refuses with a shortage until they are bought.
    (LIMESTONE_INGREDIENT, CONC),
    (AMMONIUM_CHLORIDE_INGREDIENT, CONC),
]


async def seed_reference_data(db: AsyncSession) -> None:
    """Idempotently seed global reference tables for every farm type.

    INSERT ... ON CONFLICT DO NOTHING (not a table-wide count gate): two
    first-booting workers can race safely, and a later release can add one
    new bucket, recipe, or vaccine to an already-populated installation.
    Existing reference rows are deliberately preserved; changing an existing
    definition remains an explicit data migration rather than a surprise
    startup rewrite."""
    # Serialize only this small global constant-data repair across booting
    # processes. It never locks tenant Farm rows or scans tenant histories.
    await db.execute(text("SELECT pg_advisory_xact_lock(718204613)"))
    await db.execute(
        pg_insert(BucketDefinition)
        .values(
            [
                {
                    "code": code.value,
                    "name": name,
                    "who": who,
                    "exit_rule": exit_rule,
                    "daily_kg_per_head": kg,
                    "sort_order": order,
                }
                for order, (code, name, who, exit_rule, kg) in enumerate(BUCKET_DEFINITIONS)
            ]
        )
        .on_conflict_do_nothing()
    )

    for recipe_code, name, description, lines in FEED_RECIPES:
        recipe_id = (
            await db.execute(
                pg_insert(FeedRecipe)
                .values(
                    code=recipe_code,
                    name=name,
                    description=description,
                )
                .on_conflict_do_nothing()
                # RETURNING tells us whether THIS process inserted the row:
                # only the winner inserts the lines, so a losing racer
                # can't duplicate them (feed_recipe_lines has no UNIQUE).
                .returning(FeedRecipe.id)
            )
        ).scalar_one_or_none()
        if recipe_id is None:
            continue  # already present, or a concurrent boot won this row and its lines
        db.add_all(
            [
                FeedRecipeLine(recipe_id=recipe_id, ingredient=ing, kg_per_100kg=kg, category=cat)
                for ing, kg, cat in lines
            ]
        )

    await db.execute(
        pg_insert(VaccineTemplate)
        .values(
            [
                {
                    "name": name,
                    "first_dose_age_months": first_age,
                    "booster_weeks": booster,
                    "repeat_months": repeat,
                    "timing_note": note,
                    **VACCINE_TEMPLATE_METADATA[name]._asdict(),
                }
                for name, first_age, booster, repeat, note in VACCINE_TEMPLATES
            ]
        )
        .on_conflict_do_nothing()
    )

    await db.commit()


def _ingredient_values() -> Any:
    """VALUES relation of (ingredient, category)."""
    rows = [(ingredient, category) for ingredient, category in FARM_INGREDIENTS]
    return (
        values(
            column("ingredient", String(120)),
            column("category", String(20)),
            name="seed_ingredients",
        )
        .data(rows)
        .alias("seed_ingredients")
    )


async def _seed_farm_inventories(
    db: AsyncSession,
    farm_id: int | None = None,
    *,
    farm_ids: list[int] | None = None,
) -> None:
    """Insert every missing canonical ingredient for one farm or all farms.

    The INSERT .. SELECT keeps startup's bind count independent of tenant
    count. ON CONFLICT makes concurrent app boots/new-farm retries safe and
    deliberately preserves quantities, prices, and operator-edited reorder
    levels (PATCH /api/feeding/inventory/{item_id}) on rows that already
    exist.

    Rows start at 0 kg with NO alert level (reorder_level NULL, feeding-05):
    alerts are opt-in once the manager enters stock and sets a level for what
    the farm actually buys. A fixed 100 kg level put a reorder duty for every
    one of these ingredients on a new farm's board, the unused ones included.
    """
    ingredients = _ingredient_values()
    source = select(
        Farm.id,
        ingredients.c.ingredient,
        ingredients.c.category,
        literal("kg"),
        literal(0.0),
    ).select_from(Farm.__table__.join(ingredients, true()))
    if farm_id is not None and farm_ids is not None:
        raise ValueError("provide farm_id or farm_ids, not both")
    if farm_id is not None:
        source = source.where(Farm.id == farm_id)
    elif farm_ids is not None:
        if not farm_ids:
            return
        source = source.where(Farm.id.in_(farm_ids))
    await db.execute(
        pg_insert(FeedInventory)
        .from_select(
            [
                "farm_id",
                "ingredient",
                "category",
                "unit",
                "qty_on_hand",
            ],
            source,
        )
        .on_conflict_do_nothing(constraint="uq_feed_inventory_farm_ingredient")
    )
    await db.flush()


async def seed_farm_inventory(db: AsyncSession, farm_id: int) -> None:
    """Repair/seed all canonical zero-stock ingredient rows for one farm."""
    await _seed_farm_inventories(db, farm_id)


def _free_preset_role_name(preset_name: str, code: str, taken: set[str]) -> str:
    """Return a display name no active role on this farm already holds.

    `uq_roles_farm_active_name` is a real partial unique index on
    (farm_id, name), and nothing reserves preset names: an owner may already
    have created a custom role literally called "Feeder".  A preset's stable
    identity is its `code`, so a decorated display name is fully functional —
    whereas inserting the colliding name raises IntegrityError and takes every
    other tenant's repair down with it.
    """
    if preset_name not in taken:
        return preset_name
    suffixed = f"{preset_name} ({code})"
    candidate = suffixed
    ordinal = 2
    while candidate in taken:
        candidate = f"{suffixed} {ordinal}"
        ordinal += 1
    return candidate


def _add_missing_preset_roles(
    db: AsyncSession,
    farm_id: int,
    existing_codes: set[str | None],
    active_names: set[str],
) -> None:
    """Queue inserts for the preset roles a farm doesn't have yet (flush by
    caller).  `active_names` is updated with each chosen name so two presets
    cannot collide with each other either."""
    for preset in ROLE_PRESETS:
        if preset["code"] in existing_codes:
            continue
        name = _free_preset_role_name(preset["name"], preset["code"], active_names)
        active_names.add(name)
        db.add(
            Role(
                farm_id=farm_id,
                code=preset["code"],
                name=name,
                description=preset["description"],
                permissions=json.dumps(preset["permissions"]),
            )
        )


def _role_identity_rows(
    rows: Iterable[tuple[str | None, str, datetime | None]],
) -> tuple[set[str | None], set[str]]:
    """Split (code, name, deleted_at) rows into seeded codes and taken names.

    Codes deliberately include tombstoned roles (a preset code is never
    re-created), while only live rows reserve a name — the unique index is
    partial on `deleted_at IS NULL`.
    """
    codes: set[str | None] = set()
    names: set[str] = set()
    for code, name, deleted_at in rows:
        codes.add(code)
        if deleted_at is None:
            names.add(name)
    return codes, names


async def seed_default_roles(db: AsyncSession, farm_id: int) -> None:
    """Idempotently seed the RBAC role presets (MOVER, VET, CLEANER, ...) for
    a farm. Existing roles — including edited presets — are left untouched.

    The farm row is the per-tenant seed mutex.  A uniqueness constraint on
    role name alone cannot make an INSERT-only approach safe because preset
    names are editable while their codes are the stable identity.  Locking
    before reading codes serializes concurrent app boots and farm-creation
    retries without overwriting an operator's edits.

    A Farm ROW lock is correct here, unlike the manual-duty queue in
    `services.tasks.lock_manual_task_queue`, which uses an advisory lock.
    The difference is what the holder already owns: this function's own
    `roles` INSERT takes FOR KEY SHARE on the very same Farm row, and its
    callers (farm creation, the legacy-repair worker) reach it already holding
    that row.  Taking the row first is therefore the consistent order; an
    advisory lock would invert against those callers and deadlock — which is
    exactly what `test_concurrent_role_seed_serializes_on_farm_row` pins.
    """
    await db.execute(select(Farm.id).where(Farm.id == farm_id).with_for_update())
    result = await db.execute(
        select(Role.code, Role.name, Role.deleted_at).where(Role.farm_id == farm_id)
    )
    codes, names = _role_identity_rows(
        [(code, name, deleted_at) for code, name, deleted_at in result.all()]
    )
    _add_missing_preset_roles(db, farm_id, codes, names)
    await db.flush()


async def seed_new_farm(db: AsyncSession, farm: Farm) -> None:
    """Everything a freshly created farm needs (flushed, caller commits)."""
    await seed_default_roles(db, farm.id)
    await seed_farm_inventory(db, farm.id)


async def repair_legacy_farms_batch(db: AsyncSession, *, batch_size: int) -> int:
    """Repair at most one finite, lock-skipping batch of legacy farms."""
    if not 1 <= batch_size <= 500:
        raise ValueError("batch_size must be between 1 and 500")
    ingredients = _ingredient_values()
    # A farm needs the repair when ANY preset it should hold is missing.
    missing_role = or_(
        *[
            ~select(Role.id)
            .where(Role.farm_id == Farm.id, Role.code == code)
            .correlate(Farm)
            .exists()
            for code in sorted(preset_codes())
        ]
    )
    # A farm's canonical ingredient list is the seeded farm-ingredient list.
    expected_count = select(func.count()).select_from(ingredients).scalar_subquery()
    inventory_count = (
        select(func.count(FeedInventory.id))
        .join(ingredients, FeedInventory.ingredient == ingredients.c.ingredient)
        .where(FeedInventory.farm_id == Farm.id)
        .correlate(Farm)
        .scalar_subquery()
    )
    farm_rows = (
        await db.execute(
            select(Farm.id)
            .where(or_(missing_role, inventory_count < expected_count))
            .order_by(Farm.id)
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
    ).all()
    if not farm_rows:
        return 0
    farm_ids = [farm_id for (farm_id,) in farm_rows]

    role_rows = await db.execute(
        select(Role.farm_id, Role.code, Role.name, Role.deleted_at).where(
            Role.farm_id.in_(farm_ids)
        )
    )
    rows_by_farm: dict[int, list[tuple[str | None, str, datetime | None]]] = {}
    for selected_farm_id, code, name, deleted_at in role_rows.all():
        rows_by_farm.setdefault(selected_farm_id, []).append((code, name, deleted_at))
    for selected_farm_id in farm_ids:
        codes, names = _role_identity_rows(rows_by_farm.get(selected_farm_id, []))
        # One tenant must not be able to roll the whole batch back. A savepoint
        # per farm keeps an external-writer race (or any other per-farm insert
        # failure) from also cancelling the other claimed farms' repairs, the
        # feed-inventory repair below, and the task-role backfill that runs
        # after this call.
        try:
            async with db.begin_nested():
                _add_missing_preset_roles(db, selected_farm_id, codes, names)
                await db.flush()
        except IntegrityError:
            logger.warning(
                "legacy preset-role repair skipped farm_id=%s (conflicting role row)",
                selected_farm_id,
            )
    await _seed_farm_inventories(db, farm_ids=farm_ids)
    return len(farm_ids)


async def backfill_task_assignments_batch(db: AsyncSession, *, batch_size: int) -> int:
    """Assign at most one finite, lock-skipping batch of legacy duties.

    Besides older auto-generated duties, D9 requires every live personal duty
    to retain the assignee's role as a fallback.  Retained inactive membership
    rows make that lookup stable without rewriting lifetime task history in an
    access-revocation request.
    """
    if not 1 <= batch_size <= 10_000:
        raise ValueError("batch_size must be between 1 and 10000")
    pending_personal_without_role = and_(
        Task.status == TaskStatus.PENDING.value,
        Task.assigned_user_id.is_not(None),
        Task.assigned_role_id.is_(None),
    )
    legacy_generated_without_role = and_(
        Task.auto_generated.is_(True),
        Task.assigned_role_id.is_(None),
        Task.category.in_(list(TASK_CATEGORY_ROLE_MAP)),
    )
    candidate = or_(pending_personal_without_role, legacy_generated_without_role)

    # Do not let one currently unresolvable low-ID row monopolize every
    # ordered batch.  SKIP LOCKED only skips rows held by *other* transactions;
    # after this transaction commits, an unchanged row is immediately selected
    # again.  That used to starve every later repair forever (and made the
    # hourly worker burn its complete max-batch budget on the same rows).
    #
    # A personal assignment can be recovered from its retained same-farm
    # membership.  Otherwise, mapped generated duties can use the farm's live
    # preset role.  Correlated EXISTS predicates keep the claim set limited to
    # rows that have one of those sources *now*; a later membership/role repair
    # makes a previously skipped row eligible automatically.
    # A membership fallback is only usable while its role is live.  Account
    # deletion retains membership rows (FK/audit anchors) and `_member_count`
    # only counts live users, so a custom role whose last holders were all
    # tombstoned users can itself be soft-deleted while a retained membership
    # still points at it.  The request path refuses such a role
    # (`Role.deleted_at IS NULL` in api.tasks); without the same filter here
    # the repair would pin a defunct role onto a duty — and, because the claim
    # query would keep matching the unresolved row, re-claim it every pass.
    membership_role_exists = (
        select(FarmMembership.id)
        .join(Role, Role.id == FarmMembership.role_id)
        .where(
            FarmMembership.farm_id == Task.farm_id,
            FarmMembership.user_id == Task.assigned_user_id,
            Role.deleted_at.is_(None),
        )
        .correlate(Task)
        .exists()
    )
    # A generated duty routes to its category's candidate preset codes.
    preset_role_exists = or_(
        *[
            and_(
                Task.category == category,
                select(Role.id)
                .where(
                    Role.farm_id == Task.farm_id,
                    Role.code.in_(task_role_codes(category)),
                    Role.deleted_at.is_(None),
                )
                .correlate(Task)
                .exists(),
            )
            for category in TASK_CATEGORY_ROLE_MAP
        ]
    )
    resolvable = or_(
        and_(Task.assigned_user_id.is_not(None), membership_role_exists),
        preset_role_exists,
    )
    tasks = list(
        (
            await db.execute(
                select(Task)
                .join(Farm, Farm.id == Task.farm_id)
                .where(candidate, resolvable)
                .order_by(Task.id)
                .limit(batch_size)
                # of=Task: a bare FOR UPDATE would also lock the joined Farm
                # rows for this whole worker transaction, resurrecting the
                # Task->Farm / Farm->Task deadlock cycle the phased repair
                # below exists to prevent and stalling every farm-FK insert
                # on the claimed farms.
                .with_for_update(skip_locked=True, of=Task)
            )
        ).scalars()
    )
    if not tasks:
        return 0
    farm_ids = sorted({task.farm_id for task in tasks})
    personal_pairs = sorted(
        {
            (task.farm_id, task.assigned_user_id)
            for task in tasks
            if task.assigned_user_id is not None
        }
    )
    membership_roles: dict[tuple[int, int], int] = {}
    if personal_pairs:
        membership_rows = await db.execute(
            select(
                FarmMembership.farm_id,
                FarmMembership.user_id,
                FarmMembership.role_id,
            )
            # Mirror the eligibility probe above: a membership pointing at a
            # soft-deleted role must not resolve — the duty falls through to
            # its live category preset (or stays unclaimed) instead of being
            # stamped with a defunct role.
            .join(Role, Role.id == FarmMembership.role_id)
            .where(
                tuple_(FarmMembership.farm_id, FarmMembership.user_id).in_(personal_pairs),
                Role.deleted_at.is_(None),
            )
            .order_by(FarmMembership.farm_id, FarmMembership.user_id)
            # Match the request/lazy-repair path: the role fallback must not
            # change after we read it but before the task FK is written.
            .with_for_update(read=True)
        )
        membership_roles = {
            (farm_id, user_id): role_id for farm_id, user_id, role_id in membership_rows.all()
        }
    role_codes = set(TASK_ROLE_CODES)
    role_rows = await db.execute(
        select(Role.farm_id, Role.code, Role.id).where(
            Role.farm_id.in_(farm_ids),
            Role.code.in_(role_codes),
            Role.deleted_at.is_(None),
        )
    )
    roles = {(farm_id, code): role_id for farm_id, code, role_id in role_rows.all()}
    assigned = 0
    for task in tasks:
        role_id = (
            membership_roles.get((task.farm_id, task.assigned_user_id))
            if task.assigned_user_id is not None
            else None
        )
        if role_id is None:
            for code in task_role_codes(task.category):
                role_id = roles.get((task.farm_id, code))
                if role_id is not None:
                    break
        if role_id is not None:
            task.assigned_role_id = role_id
            assigned += 1
    await db.flush()
    if assigned != len(tasks):
        # A membership/role may still change between the correlated eligibility
        # probe and the locked source-row reads.  That race is harmless: the
        # unresolved row remains eligible for a later pass once a source is
        # stable, while this already-bounded claim still lets the caller
        # continue its current batch budget.
        logger.info("task role backfill resolved %d of %d claimed duties", assigned, len(tasks))
    # Report rows claimed, not rows written: the caller compares this with the
    # batch size to decide whether another finite pass may contain work.
    return len(tasks)


async def repair_legacy_data_batch(
    db: AsyncSession,
    *,
    farm_batch_size: int,
    task_batch_size: int,
) -> tuple[int, int]:
    """One bounded repair unit for the non-blocking maintenance worker.

    Farm repair takes ``Farm FOR UPDATE`` while task backfill takes ``Task FOR
    UPDATE``.  Do not retain the farm locks across the task phase: a live
    recurring-task transition can already hold that Task and then need a Farm
    FK ``KEY SHARE`` lock for its successor insert.  Combining both phases in
    one transaction creates Farm -> Task opposite Task -> Farm and lets
    PostgreSQL deadlock the maintenance worker with a valid request.

    The farm phase is therefore an independently committed unit.  The caller
    commits (or rolls back) the task phase as usual.
    """
    farms = await repair_legacy_farms_batch(db, batch_size=farm_batch_size)
    await db.commit()
    tasks = await backfill_task_assignments_batch(db, batch_size=task_batch_size)
    return farms, tasks


async def seed_startup(db: AsyncSession) -> None:
    """Boot-critical work is fixed-size global reference data only.

    Existing-tenant repairs run after readiness in finite SKIP LOCKED batches;
    a rolling deploy must never lock/materialize every Farm or orphan Task.
    New farms remain synchronously initialized by ``seed_new_farm``.
    """
    await seed_reference_data(db)
