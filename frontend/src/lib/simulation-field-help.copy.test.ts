import { describe, expect, it } from "vitest";

import { farmVocabulary } from "@/lib/farm-vocabulary";
import { SIMULATION_HELP_PATHS, simulationFieldHelp } from "@/lib/simulation-field-help";

const goat = farmVocabulary;

describe("simulationFieldHelp — every documented field key resolves", () => {
  it("covers all 156 assumption fields across all 12 sections", () => {
    // 156 since planning-02: sales.festival_min_age_months and
    // sales.festival_uplift_scope.
    expect(SIMULATION_HELP_PATHS).toHaveLength(156);
    for (const path of [
      "meta.horizon_months",
      "herd.does",
      "herd.bucks",
      "herd.foundation_flock_state",
      "reproduction.max_services_before_cull",
      "reproduction.weaning_days",
      "reproduction.lactation_months",
      "mortality.kid_pre_weaning",
      "culling.buck_doe_ratio",
      "growth.growth_regime",
      "growth.weight_by_age_months",
      "sales.manure_income_per_adult_per_year",
      "sales.milk_sale_litres_per_doe_day",
      "sales.milk_price_per_litre",
      "sales.festival_min_age_months",
      "sales.festival_uplift_scope",
      "feed.water_litres_lactating_doe_per_day",
      "feed.fodder_storage_loss_fraction_monthly",
      "costs.capacity_basis",
      "finance.nlm_subsidy",
      "finance.reinvestment_rate_annual",
      "risk.market_crash_price_multiplier",
      "optimization.loan_fraction_step",
    ]) {
      expect(SIMULATION_HELP_PATHS).toContain(path);
    }
  });

  it("carries no dairy-machinery or retired sexed-semen keys (meat-goat profile)", () => {
    for (const path of [
      "sales.lactation_milk_litres",
      "sales.milk_price_per_kg_fat",
      "sales.milk_fat_pct",
      "sales.milk_persistency_monthly",
      "sales.milk_curve_shape",
      "sales.milk_peak_day",
      "sales.monthly_milk_yield_multipliers",
      "sales.monthly_milk_price_multipliers",
      "sales.annual_milk_price_growth_rate",
      "sales.calf_milk_litres_per_day_per_calf",
      "sales.male_calf_sell_at_birth_fraction",
      "sales.male_calf_price_per_head",
      "reproduction.sexed_semen_services",
      "reproduction.sexed_female_fraction",
      "reproduction.sexed_conception_multiplier",
      "risk.disease_milk_yield_multiplier",
    ]) {
      expect(SIMULATION_HELP_PATHS, path).not.toContain(path);
    }
    // Retired keys must have no explanation at all (risk keys resolve through
    // the generic Monte Carlo machinery regardless of the variable).
    for (const path of [
      "sales.milk_price_per_kg_fat",
      "sales.calf_milk_litres_per_day_per_calf",
      "sales.male_calf_price_per_head",
      "reproduction.sexed_semen_services",
    ]) {
      expect(simulationFieldHelp(path, goat), path).toBeNull();
    }
  });

  it.each(SIMULATION_HELP_PATHS)("explains %s", (path) => {
    for (const v of [goat]) {
      const result = simulationFieldHelp(path, v);
      expect(result, `${path} (${v.typeLabel})`).not.toBeNull();
      expect(result!.label.trim()).not.toBe("");
      expect(result!.help.body).toMatch(/\S/);
      expect(result!.help.body.length).toBeGreaterThan(20);
    }
  });

  it("returns null for unknown fields and sections", () => {
    expect(simulationFieldHelp("meta.warp_drive", goat)).toBeNull();
    expect(simulationFieldHelp("herd.does_typo", goat)).toBeNull();
    expect(simulationFieldHelp("totally.unknown.path", goat)).toBeNull();
    expect(simulationFieldHelp("risk", goat)).toBeNull();
  });

  it("reserves subfield addressing for the risk section only", () => {
    // "section.key.subkey" is documented as a risk-variable address; the same
    // shape anywhere else is an unknown path, not an enabled/low/high subfield.
    expect(simulationFieldHelp("herd.does.enabled", goat)).toBeNull();
    expect(simulationFieldHelp("meta.horizon_months.low", goat)).toBeNull();
    expect(simulationFieldHelp("culling.buck_doe_ratio.enabled", goat)).toBeNull();
  });
});

describe("simulationFieldHelp — species-aware labels through the editor path", () => {
  it("labels goat fields with the raw goat vocabulary", () => {
    expect(simulationFieldHelp("herd.does", goat)!.label).toBe("Does");
    expect(simulationFieldHelp("herd.bucks", goat)!.label).toBe("Bucks");
    expect(simulationFieldHelp("herd.female_kids", goat)!.label).toBe("Female Kids");
    expect(simulationFieldHelp("culling.buck_rotation_years", goat)!.label).toBe(
      "Buck Rotation Years",
    );
    expect(simulationFieldHelp("culling.buck_doe_ratio", goat)!.label).toBe("Buck Doe Ratio");
  });

});

describe("simulationFieldHelp — species-aware body copy", () => {
  it("writes goat nouns for a goat farm", () => {
    expect(simulationFieldHelp("herd.bucks", goat)!.help.body).toContain(
      "Adult bucks in the starting herd",
    );
    expect(simulationFieldHelp("herd.does", goat)!.help.body).toContain(
      "Adult breeding does in the starting herd",
    );
    expect(simulationFieldHelp("culling.buck_doe_ratio", goat)!.help.body).toContain(
      "Females per buck: one buck can serve this many does",
    );
    expect(simulationFieldHelp("feed.dmi_grower", goat)!.help.body).toContain(
      "Dry-matter intake of a grower",
    );
  });

  it("describes the engine's actual sire-limited natural-service behavior", () => {
    const bucks = simulationFieldHelp("herd.bucks", goat)!.help.body;
    const autoPurchase = simulationFieldHelp("herd.auto_purchase_bucks", goat)!.help.body;

    expect(`${bucks} ${autoPurchase}`).not.toMatch(/\bAI\b|unlimited/i);
    expect(bucks).toContain("0 bucks and auto-purchase off, no females can be served");
    expect(autoPurchase).toContain("0 bucks means zero service capacity");
  });

});

describe("simulationFieldHelp — risk variables", () => {
  it("labels the risk variable parent row", () => {
    expect(simulationFieldHelp("risk.meat_price", goat)!.label).toBe("Meat price");
    expect(simulationFieldHelp("risk.conception_rate", goat)!.label).toBe("Conception rate");
    expect(simulationFieldHelp("risk.adult_mortality", goat)!.label).toBe("Adult doe mortality");
    expect(simulationFieldHelp("risk.kid_mortality", goat)!.label).toBe("Kid mortality");
    expect(simulationFieldHelp("risk.litter_size", goat)!.label).toBe(
      "Litter size (kids per birth)",
    );
  });

  it("describes the Monte Carlo draw with the lower-cased variable name", () => {
    const goatBody = simulationFieldHelp("risk.adult_mortality", goat)!.help.body;
    expect(goatBody).toContain("uncertainty on the adult doe mortality:");
    expect(goatBody).toContain("between the low and high values below");
    expect(simulationFieldHelp("risk.fodder_yield", goat)!.help.body).toContain(
      "uncertainty on the fodder yield:",
    );
  });

  it("humanizes risk variables the table does not know", () => {
    const unknown = simulationFieldHelp("risk.mastitis_somatic_score", goat);
    expect(unknown!.label).toBe("mastitis somatic score");
    expect(unknown!.help.body).toContain("uncertainty on the mastitis somatic score:");
    const unknownSub = simulationFieldHelp("risk.mastitis_somatic_score.enabled", goat);
    expect(unknownSub!.label).toBe("mastitis somatic score — enabled");
    expect(unknownSub!.help.body).toBe(
      "Turn this uncertainty on/off in the Monte Carlo draws. Off = the parameter stays fixed at its base value in every risk run.",
    );
  });

  it("explains each low/high/enabled subfield", () => {
    expect(simulationFieldHelp("risk.seed.enabled", goat)!.label).toBe("seed — enabled");
    expect(simulationFieldHelp("risk.seed.enabled", goat)!.help.body).toBe(
      "Turn this uncertainty on/off in the Monte Carlo draws. Off = the parameter stays fixed at its base value in every risk run.",
    );
    expect(simulationFieldHelp("risk.seed.low", goat)!.label).toBe("seed — low");
    expect(simulationFieldHelp("risk.seed.low", goat)!.help.body).toBe(
      "The lowest multiplier drawn — 0.8 means the parameter can fall to 80% of its base value in a bad draw. Must bracket 1.0.",
    );
    expect(simulationFieldHelp("risk.seed.high", goat)!.label).toBe("seed — high");
    expect(simulationFieldHelp("risk.seed.high", goat)!.help.body).toBe(
      "The highest multiplier drawn — 1.2 means the parameter can rise to 120% of its base value. Must bracket 1.0.",
    );
    expect(simulationFieldHelp("risk.feed_price.high", goat)!.label).toBe("Feed price — high");
  });

  it("returns null for unknown risk subfields and bare section names", () => {
    expect(simulationFieldHelp("risk.seed.bogus", goat)).toBeNull();
    expect(simulationFieldHelp("risk.mastitis_somatic_score.bogus", goat)).toBeNull();
  });
});
