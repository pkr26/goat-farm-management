/**
 * quarantine-v2 round B, repair 1: the shared libraries.
 *
 * - RF-01: parseCount reads plain digits and Western or Indian grouping
 *   ('1,200', '1,20,000', '12,34,567'); anything else ('40 epg', '12.5',
 *   '1,2000', '0,500', '00,123') is invalid, never a silent blank (IR14).
 * - RF-08: the duty-text variants and clauses (the re-drench's oxyclozanide
 *   swap, the drench catch-up's re-drench and fluke variants, the fluke
 *   drench's missed-baseline clause, the second serology, the arrival-look
 *   scan review), in English and Telugu; the new args never render as text.
 * - RF-09: mapServerError and the tablet's mapWorkerServerError name each new
 *   refusal (a sample before its floor or after the pooled window, a weight
 *   to confirm or past belief, each goat's treatment need, the slaughter
 *   problems a certificate lifts and their put-down variants). CLASS
 *   everywhere keeps today's sentence.
 * - RF-14: a dose line names where its weight came from.
 */

import { describe, expect, it } from "vitest";

import type { MedicineDoseOut } from "@/api/generated/models";
import { ApiError } from "@/lib/api-client";
import { formatDate } from "@/lib/format";
import { translate, type Language, type TFn } from "@/lib/i18n";
import { countInvalid, parseCount } from "@/lib/lab-tests";
import { doseText } from "@/lib/medicines";
import { mapServerError, mapWorkerServerError } from "@/lib/server-error-phrases";
import { resolveTaskTitle } from "@/lib/task-title";

const LANGUAGES: readonly Language[] = ["en", "te"];

function tFor(language: Language): TFn {
  return ((key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
    translate(language, key, vars)) as TFn;
}

describe("RF-01: parseCount", () => {
  it.each([
    ["1200", 1200],
    ["0", 0],
    ["1,200", 1200],
    ["12,000", 12000],
    ["1,234,567", 1234567],
    ["1,20,000", 120000],
    ["12,34,567", 1234567],
    [" 40 ", 40],
  ])("reads %s as %i", (raw, value) => {
    expect(parseCount(raw)).toEqual({ kind: "ok", value });
    expect(countInvalid(raw)).toBe(false);
  });

  it.each(["40 epg", "12.5", "1,2000", "0,500", "00,123", "1,,200", "-5", "two", "60 days", ",200"])(
    "refuses %s",
    (raw) => {
      expect(parseCount(raw).kind).toBe("invalid");
      expect(countInvalid(raw)).toBe(true);
    },
  );

  it("treats a blank field as blank, never as zero", () => {
    expect(parseCount("").kind).toBe("blank");
    expect(parseCount("   ").kind).toBe("blank");
    expect(countInvalid("")).toBe(false);
  });
});

describe("RF-08: the duty-text variants and clauses", () => {
  const NEW_ARGS = {
    sources: ["result:9"],
    trigger_on: "2027-03-19",
    not_before: "2027-03-20",
    not_after: "2027-03-04",
    treat_from: "2027-03-01",
    ask_key: "quarantine_brucellosis_confirm",
    case_goat: 11,
  };

  it.each(LANGUAGES)("renders the re-drench's oxyclozanide swap, not both (%s)", (language) => {
    const title = resolveTaskTitle(
      {
        title: "x",
        title_key: "quarantine_redrench",
        title_args: { batch_id: 7, oxyclozanide: true, ...NEW_ARGS },
        purchase_batch_id: 7,
      },
      language,
    );
    expect(title).toContain(translate(language, "taskGen.quarantine_redrench_oxyclozanide"));
    if (language === "en") {
      expect(title).toContain("oxyclozanide 15 mg/kg in place of closantel, not both");
    }
  });

  it.each(LANGUAGES)("renders the drench catch-up's re-drench and fluke variants (%s)", (language) => {
    const redrench = resolveTaskTitle(
      {
        title: "x",
        title_key: "quarantine_drench_catch_up",
        title_args: { batch_id: 7, tags: ["B7-01", "B7-02"], redrench: true, oxyclozanide: true, ...NEW_ARGS },
        purchase_batch_id: 7,
      },
      language,
    );
    expect(redrench).toContain(
      translate(language, "taskGen.quarantine_drench_catch_up_redrench", { tags: "B7-01, B7-02" }),
    );
    expect(redrench).toContain(translate(language, "taskGen.quarantine_redrench_oxyclozanide"));
    const fluke = resolveTaskTitle(
      {
        title: "x",
        title_key: "quarantine_drench_catch_up",
        title_args: { batch_id: 7, tags: ["B7-01"], fluke: true, ...NEW_ARGS },
        purchase_batch_id: 7,
      },
      language,
    );
    expect(fluke).toContain(translate(language, "taskGen.quarantine_drench_catch_up_fluke", { tags: "B7-01" }));
    if (language === "en") {
      expect(fluke).toContain("triclabendazole only");
      expect(fluke).not.toContain("closantel");
    }
  });

  it.each(LANGUAGES)("renders the missed-baseline clause and the second serology (%s)", (language) => {
    const presumptive = resolveTaskTitle(
      {
        title: "x",
        title_key: "quarantine_fluke_drench",
        title_args: { batch_id: 7, baseline_missed: true, ...NEW_ARGS },
        purchase_batch_id: 7,
      },
      language,
    );
    expect(presumptive).toContain(translate(language, "taskGen.quarantine_fluke_drench_baseline_missed"));
    const confirm = resolveTaskTitle(
      {
        title: "x",
        title_key: "quarantine_brucellosis_rbpt",
        title_args: { batch_id: 7, tags: ["B7-01"], confirm: true, optional: ["IELISA", "CFT"], ...NEW_ARGS },
        purchase_batch_id: 7,
      },
      language,
    );
    expect(confirm).toContain(
      translate(language, "taskGen.quarantine_brucellosis_rbpt_confirm", { tags: "B7-01" }),
    );
    const review = resolveTaskTitle(
      {
        title: "x",
        title_key: "quarantine_scan_review",
        title_args: { tag: "B7-01", problem: "OPEN_BUT_ARRIVAL_LATE_PREGNANT" },
        purchase_batch_id: 7,
      },
      language,
    );
    expect(review).toBe(translate(language, "taskGen.quarantine_scan_review_arrival", { tag: "B7-01" }));
  });

  it("never renders the new args as text", () => {
    for (const language of LANGUAGES) {
      for (const [titleKey, extra] of [
        ["quarantine_redrench", { oxyclozanide: true }],
        ["quarantine_fluke_drench", { baseline_missed: true }],
        ["quarantine_drench_catch_up", { tags: ["B7-01"], redrench: true }],
        ["quarantine_brucellosis_rbpt", { tags: ["B7-01"], confirm: true }],
        ["quarantine_count_catch_up", { tags: ["B7-01"], after_redrench: true }],
      ] as const) {
        const title = resolveTaskTitle(
          {
            title: "fallback title",
            title_key: titleKey,
            title_args: { batch_id: 7, ...extra, ...NEW_ARGS, fluke: false, organism: "THEILERIA" },
            purchase_batch_id: 7,
          },
          language,
        );
        expect(title, `${titleKey} ${language}`).not.toBe("fallback title");
        for (const leaked of [
          "result:9",
          "2027-03-19",
          "2027-03-20",
          "2027-03-04",
          "2027-03-01",
          "quarantine_brucellosis_confirm",
          "THEILERIA",
          "{",
        ]) {
          expect(title, `${titleKey} ${language} ${leaked}`).not.toContain(leaked);
        }
      }
    }
  });
});

function refusal(reason: string, params: Record<string, unknown>, status = 409): ApiError {
  return new ApiError(
    status,
    "Some English detail the tablet must not show",
    [],
    status === 422 ? "VALIDATION_ERROR" : "LIFECYCLE_CONFLICT",
    null,
    reason,
    params as never,
  );
}

describe("RF-09: the new refusals", () => {
  it.each(LANGUAGES)("names a sample before its floor and after the pooled window (%s)", (language) => {
    const t = tFor(language);
    for (const map of [mapServerError, mapWorkerServerError]) {
      const notDue = refusal("SAMPLE_NOT_DUE", { tag: "B7-01", from: "2027-03-19" }, 422);
      expect(map(t, notDue.detail, notDue.status, notDue.code, notDue)).toBe(
        translate(language, "serverErrors.sampleNotDue", { tag: "B7-01", date: formatDate("2027-03-19") }),
      );
      const noDate = refusal("SAMPLE_NOT_DUE", { tag: "B7-01" }, 422);
      expect(map(t, noDate.detail, noDate.status, noDate.code, noDate)).toBe(
        translate(language, "serverErrors.sampleNotDueNoDate", { tag: "B7-01" }),
      );
      const late = refusal("SAMPLE_TOO_LATE", { until: "2027-03-04" }, 422);
      expect(map(t, late.detail, late.status, late.code, late)).toBe(
        translate(language, "serverErrors.sampleTooLate", { date: formatDate("2027-03-04") }),
      );
    }
  });

  it.each(LANGUAGES)("names a weight to confirm and a weight past belief (%s)", (language) => {
    const t = tFor(language);
    for (const map of [mapServerError, mapWorkerServerError]) {
      const confirm = refusal(
        "WEIGHT_CONFIRM_REQUIRED",
        { tag: "B7-01", weight: 72, reference: 24, reference_kind: "BATCH_AVERAGE" },
        422,
      );
      const text = map(t, confirm.detail, confirm.status, confirm.code, confirm);
      expect(text).toContain("B7-01");
      expect(text).toBe(
        translate(language, "serverErrors.weightConfirmRequired", {
          tag: "B7-01",
          weight: "72.0",
          reference: "24.0",
        }),
      );
      const cap = refusal("WEIGHT_NOT_CREDIBLE", { tag: "B7-01", cap: 150 }, 422);
      expect(map(t, cap.detail, cap.status, cap.code, cap)).toBe(
        translate(language, "serverErrors.weightNotCredible", { tag: "B7-01", cap: "150" }),
      );
    }
  });

  it.each(LANGUAGES)("names each goat's treatment need, and keeps today's text for CLASS (%s)", (language) => {
    const t = tFor(language);
    const classOnly = refusal("TREATMENT_RECORD_REQUIRED", {
      tags: ["B7-01", "B7-02"],
      more: 3,
      needs: ["CLASS", "CLASS"],
      need_from: ["", ""],
    });
    expect(mapServerError(t, classOnly.detail, classOnly.status, classOnly.code, classOnly)).toBe(
      translate(language, "serverErrors.treatmentRecordRequired", { tags: "B7-01, B7-02 +3" }),
    );
    const mixed = refusal("TREATMENT_RECORD_REQUIRED", {
      tags: ["B7-01", "B7-02", "B7-03", "B7-04", "B7-05"],
      more: 0,
      needs: ["CLASS", "INJECTION", "ROUTE_UNKNOWN", "REPEAT_GAP", "ORGANISM"],
      need_from: ["", "", "", "2027-03-25", ""],
    });
    const item = (tag: string, need: Parameters<typeof translate>[1], vars?: Record<string, string>) =>
      translate(language, "serverErrors.treatmentRecordRequiredItem", { tag, need: translate(language, need, vars) });
    const expected = translate(language, "serverErrors.treatmentRecordRequired", {
      tags: [
        item("B7-01", "serverErrors.treatmentRecordRequiredClass"),
        item("B7-02", "serverErrors.treatmentRecordRequiredInjection"),
        item("B7-03", "serverErrors.treatmentRecordRequiredRouteUnknown"),
        item("B7-04", "serverErrors.treatmentRecordRequiredRepeat", { date: formatDate("2027-03-25") }),
        item("B7-05", "serverErrors.treatmentRecordRequiredOrganism"),
      ].join("; "),
    });
    for (const map of [mapServerError, mapWorkerServerError]) {
      expect(map(t, mixed.detail, mixed.status, mixed.code, mixed)).toBe(expected);
    }
    // A repeat with no readable day never shows a half-filled sentence.
    const broken = refusal("TREATMENT_RECORD_REQUIRED", {
      tags: ["B7-04"],
      more: 0,
      needs: ["REPEAT_GAP"],
      need_from: [""],
    });
    expect(mapServerError(t, broken.detail, broken.status, broken.code, broken)).not.toContain("{date}");
  });

  it.each(LANGUAGES)("names the slaughter problems a certificate lifts, and their put-down variants (%s)", (language) => {
    const t = tFor(language);
    for (const problem of [
      "OWN_AGE_UNDER_3_MONTHS",
      "AGE_UNKNOWN",
      "POSSIBLY_PREGNANT",
      "PUT_DOWN_OWN_AGE_UNDER_3_MONTHS",
      "PUT_DOWN_AGE_UNKNOWN",
      "PUT_DOWN_POSSIBLY_PREGNANT",
    ] as const) {
      const error = refusal("SLAUGHTER_ONLY", { tag: "G-1", bar: "EGGS_AFTER_REDRENCH", problem });
      for (const map of [mapServerError, mapWorkerServerError]) {
        expect(map(t, error.detail, error.status, error.code, error), problem).toBe(
          translate(language, `serverErrors.slaughterOnly.${problem}`, { tag: "G-1" }),
        );
      }
    }
  });
});

describe("RF-14: a dose line names its weight's source", () => {
  const line: MedicineDoseOut = {
    animal_id: 11,
    substance: "levamisole",
    weight_kg: 24,
    weight_date: "2027-03-01",
    mg: 180,
    ml: 2.4,
  };

  it.each(LANGUAGES)("adds the arrival check, a weighing or the batch estimate, with the date (%s)", (language) => {
    const t = tFor(language);
    for (const source of ["ARRIVAL_CHECK", "WEIGHED", "BATCH_ESTIMATE", "ENTRY"] as const) {
      const text = doseText(t, { ...line, weight_source: source }, formatDate);
      expect(text).toContain(translate(language, `health.doseWeight.source.${source}`));
      expect(text).toContain(formatDate("2027-03-01"));
    }
    // A line with no source (an older server) reads as before.
    expect(doseText(t, line, formatDate)).toBe(
      translate(language, "health.medicine.dose.own", {
        substance: translate(language, "medicine.substance.levamisole"),
        ml: "2.4",
        mg: "180",
        weight: "24",
        date: formatDate("2027-03-01"),
      }),
    );
  });
});
