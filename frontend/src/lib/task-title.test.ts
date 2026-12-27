/**
 * Generated duty titles use the language catalog; missing keys and manual duties
 * preserve the original title.
 */

import { describe, expect, it } from "vitest";

import { translate } from "@/lib/i18n";
import en from "@/lib/i18n/en";

import { BATCH_DUTY_KEYS, resolveTaskTitle } from "./task-title";

describe("resolveTaskTitle", () => {
  it("renders a known key through the English catalog with arg interpolation", () => {
    expect(
      resolveTaskTitle(
        {
          title: "Kidding watch: G-101 (due 20-09) — check udder fill",
          title_key: "kidding_watch",
          title_args: { tag: "G-101", kidding_date: "2026-09-20", days_before: 3 },
        },
        "en",
      ),
    ).toBe(
      "Kidding watch: G-101 (due 20 Sep 2026) — check udder fill, tail-head ligaments, vulva discharge",
    );
  });

  it("renders the same duty in Telugu with a localized date", () => {
    const rendered = resolveTaskTitle(
      { title: "fallback", title_key: "kidding_due", title_args: { tag: "G-101" } },
      "te",
    );
    expect(rendered).toBe("ప్రసవం రానుంది: G-101");
  });

  it("renders the due-day labor watch variant when days_before is 0", () => {
    const rendered = resolveTaskTitle(
      {
        title: "fallback",
        title_key: "kidding_watch",
        title_args: { tag: "G-7", kidding_date: "2026-09-20", days_before: 0 },
      },
      "te",
    );
    expect(rendered).toContain("G-7");
    expect(rendered).toContain("రాత్రంతా ప్రసవ గమనింపు");
    expect(rendered).toContain("15–20 నిమిషాల్లో");
  });

  it("maps the contract's English month names onto localized month keys", () => {
    expect(
      resolveTaskTitle(
        {
          title: "fallback",
          title_key: "fmd_vaccination_round",
          title_args: { month: "March", year: 2027 },
        },
        "te",
      ),
    ).toContain("మార్చి 2027");
    // Numeric months work defensively too.
    expect(
      resolveTaskTitle(
        {
          title: "fallback",
          title_key: "deworming_round",
          title_args: { month: "9", year: 2026 },
        },
        "en",
      ),
    ).toContain("September 2026");
  });

  it("renders every final contract key from the catalog", () => {
    // The 45-key contract: no key may fall back.
    const keys = [
      "pregnancy_check",
      "return_to_heat_watch",
      "pre_kidding_vaccine",
      "pre_kidding_vaccine_booster",
      "move_to_delivery",
      "move_to_pregnancy_late",
      "birthing_kit_check",
      "kidding_watch",
      "kidding_due",
      "wean_kids",
      "move_to_resting",
      "post_kidding_dam_check",
      "kidding_stall_cleanout",
      "kid_support",
      "rebreed",
      "insurance_renewal",
      "fmd_vaccination_round",
      "ppr_vaccination_round",
      "et_hs_premonsoon_round",
      "goat_pox_round",
      "ccpp_round",
      "deworming_round",
      "hoof_trimming_round",
      "ectoparasite_spray_round",
      "shed_disinfection_round",
      "monthly_weighing_round",
      "morning_feed_routine",
      "daily_water_check",
      "feed_reorder",
      "buck_rotation",
      "quarantine_arrival_inspection",
      "quarantine_rest",
      "quarantine_deworm",
      "quarantine_liver_tonic",
      "quarantine_ppr_vaccine",
      "quarantine_fecal_exam",
      "quarantine_et_tetanus_vaccine",
      "quarantine_goat_pox_vaccine",
      "quarantine_prerelease_review",
      "quarantine_fmd_vaccine",
      "quarantine_release",
      // health-03: the young-stock course and the litter's parasite checks.
      "young_stock_first_dose_round",
      "young_stock_booster_round",
      "kid_coccidiosis_check",
      "kid_weaning_parasite_check",
    ];
    expect(keys).toHaveLength(45);
    for (const key of keys) {
      // herd-vaccines-01-cadence re-baseline (R20): a title whose catalog
      // placeholder the payload leaves unfilled renders the payload's own
      // title, so each key's placeholders are filled here.
      const template = (en as Readonly<Record<string, string>>)[`taskGen.${key}`] ?? "";
      const args: Record<string, unknown> = { tag: "G-1" };
      for (const match of template.matchAll(/\{([a-z_]+)\}/g)) args[match[1]!] ??= "X";
      for (const language of ["en", "te"] as const) {
        const rendered = resolveTaskTitle(
          { title: `FALLBACK ${key}`, title_key: key, title_args: args },
          language,
        );
        expect(rendered, `${key} (${language})`).not.toBe(`FALLBACK ${key}`);
      }
    }
  });

  it("falls back to the payload title when the key is missing or unknown", () => {
    expect(resolveTaskTitle({ title: "Clean water troughs" }, "te")).toBe(
      "Clean water troughs",
    );
    expect(
      resolveTaskTitle({ title: "X", title_key: null, title_args: { tag: "G-1" } }, "te"),
    ).toBe("X");
    expect(
      resolveTaskTitle(
        { title: "New backend duty", title_key: "brand_new_kind", title_args: {} },
        "te",
      ),
    ).toBe("New backend duty");
  });

  it("coerces non-string args and skips nulls", () => {
    expect(
      resolveTaskTitle(
        {
          title: "fallback",
          title_key: "feed_reorder",
          title_args: { ingredient: "Maize", qty_on_hand: 120, reorder_level: 50, junk: null },
        },
        "en",
      ),
    ).toBe("Reorder Maize: 120 kg on hand (reorder level 50 kg)");
  });
});

/** Mutation-hardening (2026-09-23 campaign): the English-month lookup table
 *  and its 1–12 range gate, the *_date formatting arm, and the null/undefined
 *  arg skip — every entry pinned by name. */
describe("resolveTaskTitle month and date arg contracts", () => {
  const MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
  ];

  it("maps every English month name to its own translated month", () => {
    MONTHS.forEach((name) => {
      const rendered = resolveTaskTitle(
        {
          title: "fallback",
          title_key: "fmd_vaccination_round",
          title_args: { month: name, year: 2026 },
        },
        "en",
      );
      expect(rendered, name).toBe(
        `FMD vaccination round (${name} 2026) — listed animals only (young kids get it in the kids' rounds); close via a bucket/batch vaccine health event`,
      );
    });
  });

  it("translates month names to Telugu — the raw English string is not enough", () => {
    const renderTe = (month: string) =>
      resolveTaskTitle(
        { title: "fallback", title_key: "fmd_vaccination_round", title_args: { month, year: 2026 } },
        "te",
      );
    // A broken table entry falls out of the 1–12 gate and would render the
    // raw English word inside the Telugu sentence.
    expect(renderTe("January")).toContain("జనవరి");
    expect(renderTe("December")).toContain("డిసెంబర్");
  });

  it("month names are case-insensitive and numeric strings pass the range gate", () => {
    const render = (month: string | number) =>
      String(
        resolveTaskTitle(
          { title: "fallback", title_key: "fmd_vaccination_round", title_args: { month, year: 2026 } },
          "en",
        ),
      ).match(/\((.*) 2026\)/)?.[1];
    expect(render("SEPTEMBER")).toBe("September");
    expect(render("1")).toBe("January");
    expect(render("3")).toBe("March");
    expect(render("12")).toBe("December");
    // Outside 1–12 the raw value renders, never a month name.
    expect(render("0")).toBe("0");
    expect(render("13")).toBe("13");
    expect(render("vacation")).toBe("vacation");
  });

  it("formats *_date args but leaves non-date names and non-ISO values raw", () => {
    const rendered = resolveTaskTitle(
      {
        title: "fallback",
        title_key: "pregnancy_check",
        title_args: { tag: "G-1", breeding_date: "2026-02-05" },
      },
      "en",
    );
    expect(rendered).toBe("Pregnancy check: G-1 (bred 5 Feb 2026)");

    // Non-ISO values and non-date names fall through untouched.
    const raw = resolveTaskTitle(
      {
        title: "fallback",
        title_key: "pregnancy_check",
        title_args: { tag: "G-1", breeding_date: "not-a-date" },
      },
      "en",
    );
    expect(raw).toBe("Pregnancy check: G-1 (bred not-a-date)");
  });

  it("skips null and undefined args entirely", () => {
    // The null entry comes FIRST: a `break` mutant would swallow the tag.
    const rendered = resolveTaskTitle(
      {
        title: "fallback",
        title_key: "pre_kidding_vaccine",
        title_args: { month: null, count: undefined, tag: "G-1" },
      },
      "en",
    );
    expect(rendered).toBe("Pre-kidding ET+TT vaccine: G-1");
  });
});

describe("famacha_round (2026-09-23 fix)", () => {
  it("localizes the monthly FAMACHA scoring round in both languages", () => {
    const source = {
      title: "FAMACHA scoring round — English fallback",
      title_key: "famacha_round",
      title_args: {},
    } as const;
    // health-08-worm-checks: the round scores FAMACHA with the Five Point
    // Check and names the scores that deworm (register CAL-FAMACHA).
    expect(resolveTaskTitle(source, "en")).toContain("FAMACHA and Five Point Check");
    expect(resolveTaskTitle(source, "te")).toContain("\u0c2b\u0c3e\u0c2e\u0c3e\u0c1a\u0c3e");
    expect(resolveTaskTitle(source, "te")).not.toContain("English fallback");
  });
});

/** frontend-04 (fe-i18n-telugu-1): the eleven purchase-batch quarantine
 *  protocol duties share one text per day, so the batch is the only thing
 *  that tells two groups in the quarantine ward apart. The backend titles
 *  every one "[Batch #<id>] …" and sends `batch_id` in title_args; the
 *  catalog render must keep that identity in both languages. */
describe("quarantine duties name their purchase batch (frontend-04)", () => {
  // models/helpers.py _QUARANTINE_PROTOCOL: (day offset, key, English text).
  const PROTOCOL: [number, string, string][] = [
    [
      1,
      "quarantine_arrival_inspection",
      "Day 0–1: arrival inspection — dehydration (skin tent/gums), injuries, lameness, temperature; isolate sick immediately; handle quarantine animals LAST (dedicated boots/tools)",
    ],
    [1, "quarantine_rest", "Days 1–3: rest, electrolyte/jaggery water, dry roughage only, zero grain"],
    [4, "quarantine_deworm", "Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC"],
    [5, "quarantine_liver_tonic", "Days 5–9: liver tonic in water + Vitamin AD3E injection"],
    [10, "quarantine_ppr_vaccine", "Day 10: vaccinate PPR (live viral, SC)"],
    [
      13,
      "quarantine_fecal_exam",
      "Day 13: fecal/dung sample exam — confirm day-4 deworm efficacy (record result as a FECAL_EXAM health event)",
    ],
    [20, "quarantine_et_tetanus_vaccine", "Day 20: vaccinate ET + Tetanus (toxoid, SC)"],
    [30, "quarantine_goat_pox_vaccine", "Day 30: vaccinate Goat Pox (live viral, SC)"],
    [30, "quarantine_prerelease_review", "Day 30: fecal recheck + clinical review before release"],
    [40, "quarantine_fmd_vaccine", "Day 40: vaccinate FMD (killed, SC)"],
    [45, "quarantine_release", "Day 45: 10% zinc sulfate footbath → release to FOUNDATION"],
  ];
  const PREFIX = { en: (id: number) => `[Batch #${id}] `, te: (id: number) => `[బ్యాచ్ #${id}] ` };

  function dueOn(arrival: string, day: number): string {
    const date = new Date(`${arrival}T00:00:00Z`);
    date.setUTCDate(date.getUTCDate() + day - 1);
    return date.toISOString().slice(0, 10);
  }

  /** The duty exactly as GET /api/tasks sends it (services/purchases.py). */
  function backendDuty(batchId: number, arrival: string, [day, key, english]: [number, string, string]) {
    return {
      title: `[Batch #${batchId}] ${english}`,
      title_key: key,
      title_args: { batch_id: batchId, day, due_date: dueOn(arrival, day) },
      purchase_batch_id: batchId,
    };
  }

  it("labels exactly the eleven protocol keys, and every quarantine template", () => {
    expect(PROTOCOL).toHaveLength(11);
    // animals-01 re-baseline: a male batch's day-45 release carries its own
    // key (quarantine_release_males), a twelfth labelled key for the same
    // eleventh protocol step.
    expect([...BATCH_DUTY_KEYS].sort()).toEqual(
      [...PROTOCOL.map(([, key]) => key), "quarantine_release_males"].sort(),
    );
    // A new quarantine template in the catalog must join the labelled set.
    // hfu-02 re-baseline: the herd-level catch-up round a batch's release
    // issues is no protocol duty; its own text names the batch inline.
    // animals-01-fu: quarantine_release_mixed is a render variant of the
    // release (both sexes in quarantine), never a stored key; it takes the
    // release duty's label. feeding-fu-05: quarantine_rest_late_pregnant is
    // a clause rendered after the rest duty's title, never a stored key.
    // animals-fu-01: quarantine_release_exceptions is a clause rendered
    // after the release's pens, never a stored key.
    const catalogKeys = Object.keys(en)
      .filter((key) => key.startsWith("taskGen.quarantine_"))
      .map((key) => key.slice("taskGen.".length))
      .filter(
        (key) =>
          key !== "quarantine_release_catch_up_round" &&
          key !== "quarantine_release_mixed" &&
          key !== "quarantine_release_exceptions" &&
          key !== "quarantine_rest_late_pregnant",
      );
    expect(catalogKeys.sort()).toEqual([...BATCH_DUTY_KEYS].sort());
  });

  it.each(PROTOCOL)("day %i %s leads with its batch in English and Telugu", (...entry) => {
    for (const language of ["en", "te"] as const) {
      const rendered = resolveTaskTitle(backendDuty(12, "2026-11-20", entry), language);
      expect(rendered, language).toMatch(new RegExp(`^${escapeRegExp(PREFIX[language](12))}\\S`));
      // The protocol instruction itself follows, unchanged and never raw.
      expect(rendered, language).not.toMatch(/\{\w+\}/);
      expect(rendered.slice(PREFIX[language](12).length), language).toBe(
        resolveTaskTitle({ ...backendDuty(12, "2026-11-20", entry), title_args: {}, purchase_batch_id: null }, language),
      );
    }
  });

  it("labels the batch the way the purchase batch page and batch picker do", () => {
    const duty = backendDuty(12, "2026-11-20", PROTOCOL[2]);
    for (const language of ["en", "te"] as const) {
      const rendered = resolveTaskTitle(duty, language);
      expect(rendered).toContain(translate(language, "purchases.detail.title", { id: 12 }));
      expect(translate(language, "picker.batch.optionLabel", { id: 12, count: 3 })).toContain(
        translate(language, "purchases.detail.title", { id: 12 }),
      );
    }
  });

  it("keeps the English render byte-identical to the backend's batch-prefixed title", () => {
    // The fecal exam and release lines carry intentional label fixes
    // (FECAL_EXAM, FOUNDATION); every other line is the backend's own text.
    for (const entry of PROTOCOL.filter(([, key]) => key !== "quarantine_fecal_exam" && key !== "quarantine_release")) {
      const duty = backendDuty(12, "2026-11-20", entry);
      expect(resolveTaskTitle(duty, "en")).toBe(duty.title);
    }
  });

  it("tells batch #12 (bought 20 Nov) from batch #13 (bought 26 Nov) on 29 Nov", () => {
    // The finding's scenario: both groups share the quarantine ward and both
    // duties fall due on 29 Nov — day 10 for #12, day 4 for #13.
    const ppr12 = backendDuty(12, "2026-11-20", PROTOCOL[4]);
    const deworm13 = backendDuty(13, "2026-11-26", PROTOCOL[2]);
    expect(ppr12.title_args.due_date).toBe("2026-11-29");
    expect(deworm13.title_args.due_date).toBe("2026-11-29");

    expect(resolveTaskTitle(ppr12, "en")).toBe("[Batch #12] Day 10: vaccinate PPR (live viral, SC)");
    expect(resolveTaskTitle(deworm13, "en")).toBe(
      "[Batch #13] Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC",
    );
    expect(resolveTaskTitle(ppr12, "te")).toMatch(/^\[బ్యాచ్ #12\] రోజు 10: PPR టీకా/);
    expect(resolveTaskTitle(deworm13, "te")).toMatch(/^\[బ్యాచ్ #13\] రోజు 4: /);
  });

  it("gives two batches that arrive the same day 22 distinct duty titles", () => {
    for (const language of ["en", "te"] as const) {
      const titles = [12, 13].flatMap((batchId) =>
        PROTOCOL.map((entry) => resolveTaskTitle(backendDuty(batchId, "2026-11-20", entry), language)),
      );
      expect(new Set(titles).size, language).toBe(22);
      PROTOCOL.forEach((_, index) => {
        expect(titles[index], language).toContain(`#12]`);
        expect(titles[index + PROTOCOL.length], language).toContain(`#13]`);
      });
    }
  });

  it("derives the batch from purchase_batch_id when the args do not carry it", () => {
    for (const title_args of [{ day: 4, due_date: "2026-11-29" }, {}, null, undefined, { batch_id: null }]) {
      const duty = { title: "fallback", title_key: "quarantine_deworm", title_args, purchase_batch_id: 13 };
      expect(resolveTaskTitle(duty, "en"), JSON.stringify(title_args)).toBe(
        "[Batch #13] Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC",
      );
      expect(resolveTaskTitle(duty, "te"), JSON.stringify(title_args)).toMatch(/^\[బ్యాచ్ #13\] రోజు 4: /);
    }
  });

  it("ignores a batch_id that is not a positive whole id", () => {
    for (const batch_id of [0, -3, 1.5, "", "  ", "abc", "12abc", "012", true, {}, []]) {
      const label = JSON.stringify(batch_id);
      const derived = { title: "fallback", title_key: "quarantine_ppr_vaccine", title_args: { batch_id }, purchase_batch_id: 9 };
      expect(resolveTaskTitle(derived, "en"), label).toBe("[Batch #9] Day 10: vaccinate PPR (live viral, SC)");
      const unknown = { ...derived, purchase_batch_id: null };
      expect(resolveTaskTitle(unknown, "en"), label).toBe("Day 10: vaccinate PPR (live viral, SC)");
    }
    // A numeric string id (JSON from another writer) still names the batch.
    expect(
      resolveTaskTitle({ title: "fallback", title_key: "quarantine_ppr_vaccine", title_args: { batch_id: " 21 " } }, "en"),
    ).toBe("[Batch #21] Day 10: vaccinate PPR (live viral, SC)");
  });

  it("renders as before, in the worker's language, when no batch id exists at all", () => {
    const duty = { title: "[Batch #5] Day 4: deworm — fallback", title_key: "quarantine_deworm", title_args: { day: 4 } };
    expect(resolveTaskTitle(duty, "en")).toBe("Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC");
    const telugu = resolveTaskTitle(duty, "te");
    expect(telugu).toMatch(/^రోజు 4: /);
    expect(telugu).not.toMatch(/\{\w+\}|Batch|\[/);
  });

  it("never adds a batch label to duties outside the quarantine protocol", () => {
    expect(
      resolveTaskTitle(
        { title: "fallback", title_key: "kidding_due", title_args: { tag: "G-1", batch_id: 12 }, purchase_batch_id: 12 },
        "en",
      ),
    ).toBe("Kidding due: G-1");
    expect(
      resolveTaskTitle({ title: "Weigh new goats", title_key: null, title_args: {}, purchase_batch_id: 12 }, "te"),
    ).toBe("Weigh new goats");
    expect(
      resolveTaskTitle({ title: "New batch duty", title_key: "quarantine_brand_new", title_args: { batch_id: 12 } }, "te"),
    ).toBe("New batch duty");
  });
});

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
