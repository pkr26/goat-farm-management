/**
 * quarantine-v2 round B: the duty titles, refusals, record links and
 * idempotency of the results, arrival and chain work (QV-F01 and QV-F10's
 * round-B halves).
 *
 * - Every round-B step key is a batch duty (labelled with its batch) and
 *   every goat-list one names its goats; the vet's and owner's duties name
 *   their goat, a finding's or a fever's words localized, never raw codes.
 * - The three new refusals read in words with their params.
 * - A duty's record link is labelled by the form it opens.
 * - Every new mutation route carries an Idempotency-Key.
 */

import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api-client";
import { translate, type Language, type TFn } from "@/lib/i18n";
import { isIdempotencyProtectedMutation } from "@/lib/idempotent-request";
import { mapServerError } from "@/lib/server-error-phrases";
import { BATCH_DUTY_KEYS, GOAT_LIST_KEYS, resolveTaskTitle } from "@/lib/task-title";
import { recordFormKind, recordLinkLabelKey, treatmentHintKey } from "@/lib/task-treatment";

const ROUND_B_STEPS = [
  "quarantine_skin_treatment",
  "quarantine_skin_repeat",
  "quarantine_skin_repeat_late",
  "quarantine_skin_scraping",
  "quarantine_mange_treatment",
  "quarantine_mange_repeat",
  "quarantine_blood_smear",
  "quarantine_tick_fever_treatment",
  "quarantine_redrench_counts",
  "quarantine_count_catch_up",
  "quarantine_resample",
  "quarantine_rescan",
  "quarantine_brucellosis_rbpt",
  "quarantine_brucellosis_confirm",
  "quarantine_brucellosis_reconfirm",
  "quarantine_brucellosis_retest",
  "quarantine_johnes_retest",
] as const;
const WARD_STEPS = new Set(["quarantine_skin_treatment", "quarantine_skin_repeat"]);
const LANGUAGES: Language[] = ["en", "te"];
const RAW_CODE = /\b[A-Z]{3,}(?:_[A-Z]+)+\b|\{\w+\}/;

function t(language: Language): TFn {
  return ((key: Parameters<TFn>[0], vars?: Record<string, string | number>) =>
    translate(language, key, vars)) as TFn;
}

describe("quarantine-v2 round B duty titles", () => {
  it("labels every round-B step with its batch, and names a goat list's goats", () => {
    for (const key of ROUND_B_STEPS) {
      expect(BATCH_DUTY_KEYS.has(key), key).toBe(true);
      expect(GOAT_LIST_KEYS.has(key), key).toBe(!WARD_STEPS.has(key));
      for (const language of LANGUAGES) {
        const rendered = resolveTaskTitle(
          {
            title: `[Batch #7] fallback ${key}`,
            title_key: key,
            title_args: { batch_id: 7, day: 18, animal_ids: [3], tags: ["B7-03"], source: "result:9" },
          },
          language,
        );
        expect(rendered.startsWith(language === "en" ? "[Batch #7] " : "[బ్యాచ్ #7] "), rendered).toBe(true);
        expect(rendered, rendered).not.toMatch(RAW_CODE);
        if (!WARD_STEPS.has(key)) expect(rendered.endsWith(": B7-03"), rendered).toBe(true);
      }
    }
  });

  it("names the goat on the vet's and owner's duties, with findings and signs in words", () => {
    const duties: [string, Record<string, unknown>][] = [
      ["quarantine_fever_vet", { tag: "B7-01", temperature: "40.5", signs: [] }],
      ["quarantine_fever_vet", { tag: "B7-01", temperature: "40.5", signs: ["COUGH", "MOUTH_SORES"] }],
      ["quarantine_finding_vet", { tag: "B7-01", findings: ["ORF", "LAMENESS"] }],
      ["brucellosis_isolate", { tag: "B7-01" }],
      ["brucellosis_dvo_report", { tag: "B7-01" }],
      ["johnes_report", { tag: "B7-01" }],
      ["johnes_segregate", { tag: "B7-01", kind: "positive" }],
      ["johnes_segregate", { tag: "B7-01", kind: "reactor" }],
      ["johnes_source_goats", { tag: "B7-01", tags: ["B7-02", "B7-03"] }],
      ["herd_test_sample", { tag: "B7-01", tests: ["RBPT"], kind: "SERUM", reason: "kept as a sire" }],
      ["quarantine_scan_review", { tag: "B7-01", problem: "OPEN_BUT_RECORDED_PREGNANT" }],
      ["quarantine_scan_review", { tag: "B7-01", problem: "RECORDS_CONFLICT" }],
      ["quarantine_record_pregnancy_owner", { tag: "B7-01", service_date: "2027-03-10" }],
      ["quarantine_mange_vet_review", { tag: "B7-01", count: 4 }],
      ["quarantine_separate_male", { tag: "B7-01" }],
    ];
    for (const [key, args] of duties) {
      for (const language of LANGUAGES) {
        const rendered = resolveTaskTitle({ title: `FALLBACK ${key}`, title_key: key, title_args: args }, language);
        expect(rendered.startsWith("FALLBACK"), `${key} ${language}`).toBe(false);
        expect(rendered, rendered).toContain("B7-01");
        expect(rendered, rendered).not.toMatch(RAW_CODE);
        expect(rendered.startsWith("["), rendered).toBe(false);
      }
    }
    const herd = resolveTaskTitle({ title: "x", title_key: "brucellosis_home_herd_test", title_args: {} }, "te");
    expect(herd).toBe(translate("te", "taskGen.brucellosis_home_herd_test"));
    const signs = resolveTaskTitle(
      { title: "x", title_key: "quarantine_fever_vet", title_args: { tag: "B7-01", temperature: "40.5", signs: ["COUGH"] } },
      "en",
    );
    expect(signs).toContain("cough");
    expect(signs).toContain("scheduled disease");
    const finding = resolveTaskTitle(
      { title: "x", title_key: "quarantine_finding_vet", title_args: { tag: "B7-01", findings: ["ORF"] } },
      "te",
    );
    expect(finding).toContain(translate("te", "quarantine.finding.ORF"));
    // An unknown finding code renders the payload's own title, never a raw code.
    expect(
      resolveTaskTitle(
        { title: "the payload's title", title_key: "quarantine_finding_vet", title_args: { tag: "B7-01", findings: ["NEW_THING"] } },
        "en",
      ),
    ).toBe("the payload's title");
  });
});

describe("quarantine-v2 round B refusals", () => {
  function refusal(reason: string, params: Record<string, unknown>) {
    return new ApiError(409, "Lifecycle conflict", [], "LIFECYCLE_CONFLICT", null, reason, params as never);
  }

  it("names the goats a treatment step still needs, the bar, and a slaughter-only exit", () => {
    for (const language of LANGUAGES) {
      const tr = t(language);
      const map = (error: ApiError) => mapServerError(tr, error.detail, error.status, error.code, error);
      expect(map(refusal("TREATMENT_RECORD_REQUIRED", { tags: ["B7-01", "B7-02"], more: 3 }))).toBe(
        translate(language, "serverErrors.treatmentRecordRequired", { tags: "B7-01, B7-02 +3" }),
      );
      expect(map(refusal("BREEDING_BARRED", { tag: "G-1", bar: "SIRE_RBPT_REQUIRED" }))).toBe(
        translate(language, "serverErrors.breedingBarred", {
          tag: "G-1",
          why: translate(language, "quarantine.bar.SIRE_RBPT_REQUIRED"),
        }),
      );
      expect(map(refusal("SLAUGHTER_ONLY", { tag: "G-1", bar: "BRUCELLOSIS_POSITIVE", problem: "LIVE_SALE" }))).toBe(
        translate(language, "serverErrors.slaughterOnly.LIVE_SALE", { tag: "G-1" }),
      );
    }
  });
});

describe("quarantine-v2 round B record links", () => {
  it("labels a link by the form it opens, with its hint", () => {
    expect(recordFormKind("/health/samples?task_id=4")).toBe("samples");
    expect(recordFormKind("/health/quarantine/7/arrival?task_id=3")).toBe("arrival");
    expect(recordFormKind("/health/new?create=1&type=TREATMENT")).toBeNull();
    expect(recordLinkLabelKey("/health/samples?task_id=4", "tasks")).toBe("tasks.recordSamples");
    expect(recordLinkLabelKey("/health/quarantine/7/arrival?task_id=3", "worker")).toBe("worker.recordArrivalCheck");
    expect(recordLinkLabelKey("/health/new?create=1&type=TREATMENT", "tasks")).toBe("tasks.recordTreatment");
    expect(
      treatmentHintKey({ category: "QUARANTINE", title_key: "quarantine_dung_counts", treatment_record_url: "/health/samples?task_id=4" }),
    ).toBe("tasks.recordSamplesHint");
    expect(
      treatmentHintKey({ category: "QUARANTINE", title_key: "quarantine_skin_treatment", treatment_record_url: "/health/new?create=1&type=TREATMENT&bucket=QUARANTINE" }),
    ).toBe("tasks.recordTreatmentHintQuarantine");
  });
});

describe("quarantine-v2 round B idempotency", () => {
  it("protects every new mutation route, and no read", () => {
    for (const path of [
      "/api/health/test-results/samples",
      "/api/health/test-results/samples/12/results",
      "/api/health/test-results/samples/12/void",
      "/api/health/test-results/results/9/void",
      "/api/quarantine/batches/7/arrival-inspection",
      "/api/quarantine/arrival-inspections/5/void",
      "/api/quarantine/findings/81/clear",
      "/api/quarantine/steps/40/leave-out",
    ]) {
      expect(isIdempotencyProtectedMutation(path, "POST"), path).toBe(true);
    }
    expect(isIdempotencyProtectedMutation("/api/health/test-results?task_id=4", "GET")).toBe(false);
    expect(isIdempotencyProtectedMutation("/api/quarantine/batches/7", "GET")).toBe(false);
  });
});
