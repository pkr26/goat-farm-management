/**
 * quarantine-v2 round B, repair 4: the shared libraries.
 *
 * - Every duty text that gives the four quarantine drugs says there is no
 *   levamisole for a doe whose udder is filling (R9, Q14), and every skin
 *   parasite treatment says a late-pregnant doe is treated only on the spots
 *   (pa-02 (3)), in English and Telugu. Both are read off the catalog, so a
 *   new variant of either duty cannot leave the rule out.
 * - A doe the arrival check saw late in pregnancy, with no pregnancy recorded:
 *   the vet's duty, the PPR list's reason and the tick-fever and levamisole
 *   cautions say so, with no half-filled gestation day.
 * - A sale refused for an open Johne's test reads in words.
 */

import { describe, expect, it } from "vitest";

import type { MedicineCautionOut, VaccineDeferralOut } from "@/api/generated/models";
import { ApiError } from "@/lib/api-client";
import { formatDate } from "@/lib/format";
import { translate, type Language, type TFn } from "@/lib/i18n";
import en, { type MessageKey } from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { cautionText, substanceLabel } from "@/lib/medicines";
import { mapServerError, mapWorkerServerError } from "@/lib/server-error-phrases";
import { resolveTaskTitle } from "@/lib/task-title";
import { deferralText } from "@/lib/vaccine-deferrals";

const LANGUAGES: readonly Language[] = ["en", "te"];
const CATALOG = {
  en: en as Readonly<Record<string, string>>,
  te: te as Readonly<Record<string, string>>,
};
const NO_LEVAMISOLE = {
  en: "no levamisole for a doe whose udder is filling",
  te: "పొదుగు నిండుతున్న మేకకు లెవామిసోల్ వద్దు",
};
const SPOT_ONLY = {
  en: "(late-pregnant does: spot treatment only)",
  te: "(నిండు చూడి మేకలకు అవి ఉన్న చోట మాత్రమే)",
};

function tFor(language: Language): TFn {
  return ((key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
    translate(language, key, vars)) as TFn;
}

const dutyKeys = Object.keys(en).filter((key) => key.startsWith("taskGen.")) as MessageKey[];

describe("the drench and skin duties keep their late-pregnancy rules", () => {
  it("says no levamisole for a filling udder in every text that gives the four drugs", () => {
    const fourDrugs = dutyKeys.filter((key) => /the four drugs|levamisole, ivermectin/.test(en[key]));
    // The batch's drench and re-drench, and the catch-up with its re-drench variant.
    expect(fourDrugs.sort()).toEqual([
      "taskGen.quarantine_deworm",
      "taskGen.quarantine_drench_catch_up",
      "taskGen.quarantine_drench_catch_up_redrench",
      "taskGen.quarantine_redrench",
    ]);
    for (const key of fourDrugs) {
      for (const language of LANGUAGES) {
        expect(CATALOG[language][key], `${key} ${language}`).toContain(NO_LEVAMISOLE[language]);
      }
    }
  });

  it("says spot treatment only for a late-pregnant doe in every skin parasite treatment", () => {
    const treatments = dutyKeys.filter(
      (key) => key.startsWith("taskGen.quarantine_skin_") && /treat every goat|treatment/i.test(en[key]),
    );
    expect(treatments.sort()).toEqual([
      "taskGen.quarantine_skin_repeat",
      "taskGen.quarantine_skin_repeat_late",
      // Repair 7: the treatment the ticks survived, asked again.
      "taskGen.quarantine_skin_retreat",
      "taskGen.quarantine_skin_treatment",
    ]);
    for (const key of treatments) {
      for (const language of LANGUAGES) {
        expect(CATALOG[language][key], `${key} ${language}`).toContain(SPOT_ONLY[language]);
      }
    }
  });

  it.each(LANGUAGES)("shows both rules on the goats' own re-drench with the oxyclozanide swap (%s)", (language) => {
    const title = resolveTaskTitle(
      {
        title: "x",
        title_key: "quarantine_drench_catch_up",
        title_args: { batch_id: 7, tags: ["B7-01"], redrench: true, oxyclozanide: true },
        purchase_batch_id: 7,
      },
      language,
    );
    expect(title).toContain(NO_LEVAMISOLE[language]);
    expect(title).toContain(translate(language, "taskGen.quarantine_redrench_oxyclozanide"));
    expect(title).toContain("B7-01");
  });
});

describe("a doe seen late in pregnancy at arrival, with no pregnancy recorded", () => {
  it.each(LANGUAGES)("asks the vet to record her as bought in kid (%s)", (language) => {
    const rendered = resolveTaskTitle(
      {
        title: "the payload's title",
        title_key: "quarantine_scan_review",
        title_args: { tag: "B7-01", problem: "ARRIVAL_LATE_PREGNANT", source: "inspection:3" },
        purchase_batch_id: null,
      },
      language,
    );
    expect(rendered).toBe(translate(language, "taskGen.quarantine_scan_review_looks_pregnant", { tag: "B7-01" }));
    expect(rendered).toContain("B7-01");
    expect(rendered).not.toMatch(/ARRIVAL_LATE_PREGNANT|inspection:3|\{\w+\}/);
  });

  it.each(LANGUAGES)("says why the PPR list leaves her out, with the day she was seen (%s)", (language) => {
    const looked: VaccineDeferralOut = {
      animal_id: 1,
      tag_number: "B7-01",
      reason: "PPR_LATE_PREGNANCY",
      detail: { variant: "arrival_look", on: "2027-03-01" },
    } as unknown as VaccineDeferralOut;
    const text = deferralText(looked, tFor(language), language);
    expect(text).toBe(
      translate(language, "health.deferral.pprLateLook", { on: formatDate("2027-03-01", language) }),
    );
    expect(text).not.toMatch(/\{\w+\}|arrival_look/);
    // A recorded pregnancy keeps its own sentence, with its day.
    const recorded = {
      ...looked,
      detail: { gestation_day: 95 },
    } as unknown as VaccineDeferralOut;
    expect(deferralText(recorded, tFor(language), language)).toBe(
      translate(language, "health.deferral.pprLate", { day: 95 }),
    );
  });

  it.each(LANGUAGES)("cautions her tick-fever medicine and levamisole with no gestation day (%s)", (language) => {
    const t = tFor(language);
    const caution = (kind: string, params: Record<string, string | number>): MedicineCautionOut =>
      ({ kind, animal_id: 1, tag_number: "B7-01", params }) as unknown as MedicineCautionOut;
    const shown = (item: MedicineCautionOut) => cautionText(t, item, (iso) => formatDate(iso, language));
    const drug = substanceLabel(t, "buparvaquone");
    const looked = shown(caution("TICK_FEVER_PREGNANCY", { substance: "buparvaquone" }));
    expect(looked).toBe(translate(language, "health.medicine.caution.tickFeverLateLook", { drug }));
    expect(looked).toContain(drug);
    expect(shown(caution("TICK_FEVER_PREGNANCY", { substance: "buparvaquone", gestation_day: 88 }))).toBe(
      translate(language, "health.medicine.caution.tickFeverPregnancy", { drug, day: 88 }),
    );
    expect(shown(caution("LEVAMISOLE_LATE_PREGNANCY", {}))).toBe(
      translate(language, "health.medicine.caution.levamisoleLateBucket"),
    );
  });
});

describe("a sale with a Johne's test open", () => {
  it.each(LANGUAGES)("reads in words on the board and the tablet (%s)", (language) => {
    const t = tFor(language);
    const refused = new ApiError(
      409,
      "Some English detail the tablet must not show",
      [],
      "LIFECYCLE_CONFLICT",
      null,
      "SLAUGHTER_ONLY",
      { tag: "B7-01", bar: "JOHNES_PENDING", problem: "JOHNES_PENDING" } as never,
    );
    for (const map of [mapServerError, mapWorkerServerError]) {
      const text = map(t, refused.detail, refused.status, refused.code, refused);
      expect(text).toBe(translate(language, "serverErrors.slaughterOnly.JOHNES_PENDING", { tag: "B7-01" }));
      expect(text).not.toMatch(/JOHNES_PENDING|\{\w+\}/);
    }
  });
});
