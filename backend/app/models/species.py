"""Goat biology profile: bounds, vocabulary, and lifecycle shape.

The product is goat-only: every service that needs species biology numbers
reads them from the single ``GOAT_PROFILE`` below. The lifecycle bucket graph
(models.lifecycle.LEGAL_BUCKET_TRANSITIONS) is shared across the app.

Values are per-breed commercial practice for the species this app models:
Osmanabadi goats (Navipet, Telangana).
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise

GOAT = "GOAT"


@dataclass(frozen=True)
class SpeciesProfile:
    default_breed: str
    # Vocabulary used in generated task titles and API error strings.
    parturition: str  # "kidding"
    young: str  # "kid"
    young_plural: str  # "kids"
    # Biology.
    gestation_days: int
    parturition_window_days: tuple[int, int]  # planning window around the mean
    min_gestation_days: int  # recording sanity band (after-the-fact entries)
    max_gestation_days: int
    pregnancy_check_after_service_days: int  # planned scan/PD task
    min_breeding_age_months: int
    min_breeding_weight_kg: float
    min_sire_breeding_age_months: int
    min_sire_breeding_weight_kg: float
    weaning_days: int
    postpartum_recovery_days: int
    # Gestation day when PREGNANCY_EARLY becomes PREGNANCY_LATE (goat SPEC:
    # day 100). Mirrors the seeded bucket-definition exit rules, which are the
    # operator-facing promise.
    pregnancy_late_day: int
    # Days before the expected parturition when the dam moves to DELIVERY.
    # Goats enter the kidding pen ~2 weeks out.
    prepartum_move_lead_days: int
    # Goat kids stay with the doe (RECOVERY) until weaning.
    young_stay_with_dam: bool
    # Days after kidding before a new service may be recorded; goats are
    # governed by the postpartum recovery window itself.
    voluntary_waiting_days: int
    # Consecutive FAILED services before the cull-candidate flag fires.
    failed_services_before_cull: int
    # Upper bound on recorded litter size per parturition.
    max_litter_size: int
    # Sanity band for one newborn's recorded birth weight. A fabricated kid
    # weight must not permanently satisfy the breeding weight gates (birth
    # weight coalesces into "latest weight").
    birth_weight_kg_range: tuple[float, float]
    # Cap on any single recorded live weight on the adult scale.
    max_adult_weight_kg: float
    # Husbandry-standards scheduling knobs. Defaulted (unlike the v1 fields
    # above) so later profile additions stay additive; GOAT_PROFILE still
    # pins each value explicitly for the parity test.
    # Daily watch begins this many days before the expected kidding.
    kidding_watch_start_days: int = 5
    # Birthing-kit preparation duty due this many days before expected kidding.
    birthing_kit_lead_days: int = 7
    # Dam-care + stall-cleanout tasks due kidding + 1 day.
    postpartum_care_lead_days: int = 1
    # Day of lactation when creep feed starts for the kids.
    creep_start_days: int = 14
    # Minimum RESTING days before re-entry to BREEDING; equals the flush
    # switch day (dry-off before it, flush after).
    min_rest_flush_days: int = 10
    # Bucks past this age are rotated out of the mating squad.
    buck_rotation_age_months: int = 36


GOAT_PROFILE = SpeciesProfile(
    default_breed="Osmanabadi",
    parturition="kidding",
    young="kid",
    young_plural="kids",
    gestation_days=150,
    parturition_window_days=(145, 155),
    min_gestation_days=100,
    max_gestation_days=200,
    pregnancy_check_after_service_days=32,
    # Doe first-service floor: field puberty for Osmanabadi is ~11.5 months
    # and age-at-first-kidding norms run 19-20 months, so service at 12 months
    # (plus the 22 kg weight gate) kids a maiden at ~17 months at the earliest.
    min_breeding_age_months=12,
    min_breeding_weight_kg=22.0,
    min_sire_breeding_age_months=12,
    min_sire_breeding_weight_kg=25.0,
    # Weaning policy: 60 days drives the ~8-month kidding interval this farm
    # runs; 90 days is the conservative research standard. The projection
    # mirrors whichever policy via ReproductionAssumptions.weaning_days.
    weaning_days=60,
    postpartum_recovery_days=14,
    pregnancy_late_day=100,  # SPEC: "Pregnancy A (day 35-100)" exits at day 100
    prepartum_move_lead_days=15,  # kidding pen ~2 weeks before due
    young_stay_with_dam=True,
    voluntary_waiting_days=14,
    failed_services_before_cull=2,
    max_litter_size=4,
    birth_weight_kg_range=(0.5, 8.0),
    max_adult_weight_kg=150.0,
    kidding_watch_start_days=5,
    birthing_kit_lead_days=7,
    postpartum_care_lead_days=1,
    creep_start_days=14,
    min_rest_flush_days=10,
    buck_rotation_age_months=36,
)


# ---------------------------------------------------------------------------
# quarantine-v2 round B, repair 1 (IR11): weights
# ---------------------------------------------------------------------------
# A weight 3 times or a third of her reference asks for a re-weigh (MSD's
# lowest safety index among the day-4 drench drugs: flukicides 3-6,
# levamisole 4-6); for the owner's sign-off.
WEIGHT_PLAUSIBILITY_FACTOR = 3
# The Osmanabadi weight-for-age (ILRI breed profile, agtr.ilri.org): kg at
# 0, 3, 6 and 12 months; adult doe 32 kg and buck 34 kg, reached at 24 months
# (the planner's adult_weight_age_months). For the owner's sign-off.
OSMANABADI_WEIGHT_FOR_AGE_KG: tuple[tuple[float, float], ...] = (
    (0.0, 1.84),
    (3.0, 7.69),
    (6.0, 14.08),
    (12.0, 18.62),
)
OSMANABADI_ADULT_WEIGHT_KG: dict[str, float] = {"F": 32.0, "M": 34.0}
OSMANABADI_ADULT_AGE_MONTHS = 24.0


def credible_weight_problem(weight_kg: float) -> str | None:
    """The one weight cap every weight writer applies (IR11): a weight over
    the species' credible adult scale (150 kg) is not data. Returns the
    refusal's words, or None."""
    cap = GOAT_PROFILE.max_adult_weight_kg
    if weight_kg > cap:
        return (
            f"Weight {weight_kg:g} kg exceeds the credible adult scale for this farm's species "
            f"({cap:g} kg cap)"
        )
    return None


def breed_weight_for_age(age_months: float, sex: str) -> float:
    """The Osmanabadi weight for an age in months (linear between the ILRI
    points; the adult weight from 24 months)."""
    adult = OSMANABADI_ADULT_WEIGHT_KG.get(sex, OSMANABADI_ADULT_WEIGHT_KG["F"])
    if age_months <= 0:
        return OSMANABADI_WEIGHT_FOR_AGE_KG[0][1]
    points = [*OSMANABADI_WEIGHT_FOR_AGE_KG, (OSMANABADI_ADULT_AGE_MONTHS, adult)]
    for (low_age, low_kg), (high_age, high_kg) in pairwise(points):
        if age_months <= high_age:
            share = (age_months - low_age) / (high_age - low_age)
            return low_kg + (high_kg - low_kg) * share
    return adult
