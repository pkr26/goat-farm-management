/**
 * quarantine-v2 round B, repair 5: the shared texts (P5-71, P5-101; R81).
 *
 * Every duty, reason and refusal of the repair reads in words in English and
 * Telugu, with its goats named, never a code or an unfilled placeholder:
 * - a count or a treatment moved to another day never says 'Day 18';
 * - the vet's look at a doe that looked late in pregnancy never says that no
 *   pregnancy is recorded (the seller's date may be);
 * - an Anaplasma-positive goat's drug says how many doses;
 * - every new treatment text keeps the late-pregnancy rule.
 */

import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api-client";
import { formatDate } from "@/lib/format";
import { translate, type Language, type TFn } from "@/lib/i18n";
import en, { type MessageKey } from "@/lib/i18n/en";
import { QV2B_R5_NEW_KEYS } from "@/lib/i18n/review-packet";
import te from "@/lib/i18n/te";
import { mapServerError, mapWorkerServerError } from "@/lib/server-error-phrases";
import { resolveTaskTitle } from "@/lib/task-title";
import { recordFormKind, recordLinkLabelKey, treatmentHintKey, treatmentNotDueYet } from "@/lib/task-treatment";

const LANGUAGES: readonly Language[] = ["en", "te"];
const CATALOG = {
  en: en as Readonly<Record<string, string>>,
  te: te as Readonly<Record<string, string>>,
};
/** A stored code, a leftover placeholder or a source reference. */
const RAW = /\{\w+\}|[A-Z]{3,}_[A-Z_]+|inspection:|result:/;
const ENGLISH_PAYLOAD = "the payload's own title";

function tFor(language: Language): TFn {
  return ((key: MessageKey, vars?: Record<string, string | number>) => translate(language, key, vars)) as TFn;
}

interface Stored {
  key: string;
  args: Record<string, unknown>;
  batch: number | null;
  /** The catalog text it renders (its variant's). */
  text: MessageKey;
}

const step = (key: string, args: Record<string, unknown>, text: string): Stored => ({
  key,
  args: { batch_id: 7, day: 20, due_date: "2027-03-20", animal_ids: [11], tags: ["B7-01"], sources: ["inspection:5"], ...args },
  batch: 7,
  text: `taskGen.${text}` as MessageKey,
});
const own = (key: string, args: Record<string, unknown>, text: string): Stored => ({
  key,
  args: { tag: "B7-01", batch_id: 7, sources: ["inspection:5"], ...args },
  batch: null,
  text: `taskGen.${text}` as MessageKey,
});

/** Each new duty and variant, with the arguments the server stores. */
const DUTIES: readonly Stored[] = [
  step("quarantine_footbath", { tags: undefined, animal_ids: undefined }, "quarantine_footbath"),
  step("quarantine_skin_treatment", { some_goats: true }, "quarantine_some_skin_treatment"),
  step("quarantine_skin_repeat", { some_goats: true, counts_from: { 11: "2027-03-16" } }, "quarantine_some_skin_repeat"),
  own("quarantine_skin_treatment", {}, "quarantine_one_skin_treatment"),
  own("quarantine_skin_repeat", {}, "quarantine_one_skin_repeat"),
  step("quarantine_tick_fever_treatment", { organism: "ANAPLASMA" }, "quarantine_tick_fever_treatment_anaplasma"),
  step("quarantine_dung_counts", { moved: true, tags: undefined }, "quarantine_dung_counts_moved"),
  step("quarantine_rescan", { missed: true }, "quarantine_rescan_missed"),
  step("quarantine_resample", { first_sample: true, tests: ["JOHNES_PCR"], kind: "JOHNES_FAECES" }, "quarantine_resample_first_dung"),
  own("quarantine_kid_scours_vet", {}, "quarantine_kid_scours_vet"),
  own("quarantine_kid_scours_vet", { pen: true }, "quarantine_kid_scours_vet_pen"),
  own("quarantine_kid_scours_vet", { age_unknown: true }, "quarantine_kid_scours_vet_age_unknown"),
  own("quarantine_scan_review", { problem: "SCAN_MUCH_EARLIER" }, "quarantine_scan_review_much_earlier"),
  own("quarantine_scan_review", { problem: "ARRIVAL_LATE_PREGNANT" }, "quarantine_scan_review_looks_pregnant"),
];

function rendered(duty: Stored, language: Language): string {
  return resolveTaskTitle(
    { title: ENGLISH_PAYLOAD, title_key: duty.key, title_args: duty.args, purchase_batch_id: duty.batch },
    language,
  );
}

describe("repair 5: the duties read in words", () => {
  it.each(LANGUAGES)("renders each one from the catalog, with its goat (%s)", (language) => {
    for (const duty of DUTIES) {
      const title = rendered(duty, language);
      expect(title, duty.text).not.toContain(ENGLISH_PAYLOAD);
      expect(title, duty.text).not.toMatch(RAW);
      // The catalog's own words, up to the first placeholder.
      const words = CATALOG[language][duty.text]!.split("{")[0]!;
      expect(title, duty.text).toContain(words);
      if (duty.args.tags !== undefined || duty.args.tag !== undefined) {
        expect(title, duty.text).toContain("B7-01");
      }
    }
  });

  it.each(LANGUAGES)("never names day 18 on a count moved to another day (%s)", (language) => {
    const moved = rendered(step("quarantine_dung_counts", { moved: true }, "quarantine_dung_counts_moved"), language);
    const planned = rendered(
      step("quarantine_dung_counts", { day: 18, due_date: "2027-03-18", tags: undefined }, "quarantine_dung_counts"),
      language,
    );
    expect(planned).toContain("18");
    expect(moved).not.toContain("18");
  });

  it("asks the vet how far on she is, never says that nothing is recorded", () => {
    const text = CATALOG.en["taskGen.quarantine_scan_review_looks_pregnant"]!;
    expect(text).not.toMatch(/no pregnancy is recorded/i);
    expect(text).toMatch(/how far on she is/);
    expect(text).toMatch(/not pregnant/);
  });

  it("says how many doses of oxytetracycline for Anaplasma, and keeps the plain text for the others", () => {
    const anaplasma = CATALOG.en["taskGen.quarantine_tick_fever_treatment_anaplasma"]!;
    expect(anaplasma).toContain("one long-acting dose, or one dose daily for 3 to 5 days");
    expect(CATALOG.te["taskGen.quarantine_tick_fever_treatment_anaplasma"]).toMatch(/3 నుంచి 5 రోజులు/);
    const babesia = step("quarantine_tick_fever_treatment", { organism: "BABESIA" }, "quarantine_tick_fever_treatment");
    expect(rendered(babesia, "en")).not.toContain("3 to 5 days");
  });

  it("keeps the late-pregnancy rule in every new skin treatment text", () => {
    const texts = QV2B_R5_NEW_KEYS.filter((key) => /_(some|one)_skin_/.test(key));
    expect(texts).toHaveLength(4);
    for (const key of texts) {
      expect(CATALOG.en[key], key).toContain("spot treatment only");
      expect(CATALOG.te[key], key).toContain("అవి ఉన్న చోట మాత్రమే");
    }
  });

  it.each(LANGUAGES)("says why a goat of the herd is sampled, in words (%s)", (language) => {
    const reasons = Object.keys(CATALOG.en).filter((key) => key.startsWith("quarantine.askReason."));
    expect(reasons.length).toBeGreaterThan(10);
    for (const key of reasons) {
      const code = key.slice("quarantine.askReason.".length);
      const title = rendered(
        own("herd_test_sample", { ask_key: "quarantine_resample", tests: ["RBPT"], reason: "x", reason_code: code }, "herd_test_sample_why"),
        language,
      );
      expect(title, code).toContain(CATALOG[language][key]);
      expect(title, code).toContain("B7-01");
      expect(title, code).not.toMatch(RAW);
    }
    // A reason of a newer server shows the server's own title, never the code.
    expect(
      rendered(own("herd_test_sample", { ask_key: "x", tests: ["RBPT"], reason_code: "NEW_ONE" }, "herd_test_sample_why"), language),
    ).toContain(ENGLISH_PAYLOAD);
  });
});

describe("repair 5: the links and hints of the new duties", () => {
  it("names what each link opens", () => {
    expect(recordFormKind("/health/quarantine/7?task_id=9&goat=11")).toBe("goat");
    expect(recordFormKind("/health/quarantine/7/arrival?task_id=9")).toBe("arrival");
    expect(recordFormKind("/breeding?record_pregnancy=11")).toBe("pregnancy");
    expect(recordFormKind("/health/samples?task_id=9")).toBe("samples");
    expect(recordFormKind("/health/new?create=1&type=TREATMENT")).toBeNull();
    expect(recordLinkLabelKey("/health/quarantine/7?goat=11", "tasks")).toBe("tasks.openGoat");
    expect(recordLinkLabelKey("/breeding?record_pregnancy=11", "tasks")).toBe("tasks.recordPregnancy");
  });

  it("opens a repeat's record on its due day, any other treatment's at once", () => {
    const repeat = { title_key: "quarantine_skin_repeat", due_date: "2027-03-16" };
    expect(treatmentNotDueYet(repeat, "2027-03-15")).toBe(true);
    expect(treatmentNotDueYet(repeat, "2027-03-16")).toBe(false);
    expect(treatmentNotDueYet({ title_key: "quarantine_mange_repeat", due_date: "2027-03-16" }, "2027-03-15")).toBe(true);
    expect(treatmentNotDueYet({ title_key: "quarantine_skin_treatment", due_date: "2027-03-16" }, "2027-03-15")).toBe(false);
    expect(
      treatmentHintKey({
        title_key: "quarantine_skin_repeat",
        category: "QUARANTINE",
        treatment_record_url: "/health/new?create=1&type=TREATMENT&bucket=QUARANTINE&duty=9",
      } as Parameters<typeof treatmentHintKey>[0]),
    ).toBe("tasks.recordTreatmentHintSkinRepeat");
  });
});

/** Each new refusal as the server sends it, and the words it must hold. */
const REFUSALS: readonly (readonly [string, Record<string, unknown> | null, MessageKey, Record<string, string>])[] = [
  ["SKIP_NEVER", { instead: "TEST" }, "serverErrors.skipNever.TEST", {}],
  ["SKIP_NEVER", { instead: "CLEARANCE" }, "serverErrors.skipNever.CLEARANCE", {}],
  ["SKIP_NEVER", { instead: "REPORT" }, "serverErrors.skipNever.REPORT", {}],
  ["SKIP_OWNER_ONLY", null, "serverErrors.skipOwnerOnly", {}],
  ["POOL_BEFORE_DRENCH_REQUIRED", null, "serverErrors.poolBeforeDrenchRequired", {}],
  ["QUARANTINE_LIST_CHANGED", { left: ["B7-01"], joined: [] }, "serverErrors.quarantineListChanged", {}],
  ["SAMPLE_LIST_CHANGED", { tags: ["B7-01"] }, "serverErrors.sampleListChanged", { tags: "B7-01" }],
  ["CULL_NOT_PRICED", { tag: "B7-01" }, "serverErrors.cullNotPriced", { tag: "B7-01" }],
];

function refusal(reason: string, params: Record<string, unknown> | null): ApiError {
  return new ApiError(409, "The server's English detail", [], "LIFECYCLE_CONFLICT", null, reason, params as never);
}

describe("repair 5: the refusals say what to do", () => {
  it.each(LANGUAGES)("in words, on the web and on the tablet (%s)", (language) => {
    const t = tFor(language);
    for (const map of [mapServerError, mapWorkerServerError]) {
      const said = (error: ApiError) => map(t, error.detail, error.status, error.code, error);
      for (const [reason, params, key, vars] of REFUSALS) {
        const text = said(refusal(reason, params));
        expect(text, reason).toBe(translate(language, key, vars));
        expect(text, reason).not.toMatch(RAW);
      }
      const treated = said(
        refusal("RECENT_DOSE", {
          tags: ["B7-01", "B7-02"], kinds: ["ACARICIDE", "ACARICIDE"],
          last: ["2027-03-10", "2027-03-12"], next: ["2027-03-24", "2027-03-26"],
        }),
      );
      // The day all of them may be treated again.
      expect(treated).toBe(
        translate(language, "serverErrors.recentTreatment", { tags: "B7-01, B7-02", next: formatDate("2027-03-26") }),
      );
    }
  });

  it.each(LANGUAGES)("a cull refused like the sale it would replace says why, and the ways that stay open (%s)", (language) => {
    const t = tFor(language);
    const why = Object.keys(CATALOG.en).filter((key) => key.startsWith("serverErrors.cullRefused."));
    expect(why).toHaveLength(8);
    for (const key of why) {
      const bar = key.slice("serverErrors.cullRefused.".length);
      const error = refusal("SLAUGHTER_ONLY", { tag: "B7-01", problem: "DESTINATION_REQUIRED", bar, mates: ["B8-02"] });
      const text = mapServerError(t, error.detail, error.status, error.code, error);
      expect(text, bar).toContain("B7-01");
      expect(text, bar).toContain(translate(language, key as MessageKey, { mates: "B8-02" }));
      expect(text, bar).not.toMatch(RAW);
    }
  });

  it("falls back to its general words when the parameters are not what it expects", () => {
    const t = tFor("en");
    for (const [reason, params] of [
      ["SKIP_NEVER", { instead: "SOMETHING_NEW" }],
      ["CULL_NOT_PRICED", {}],
      ["SAMPLE_LIST_CHANGED", { tags: "B7-01" }],
      ["RECENT_DOSE", { tags: ["B7-01"], next: ["soon"] }],
      ["RECENT_DOSE", { tags: ["B7-01"], next: [] }],
    ] as const) {
      const error = refusal(reason, params as Record<string, unknown>);
      const text = mapServerError(t, error.detail, error.status, error.code, error);
      expect(text, reason).not.toMatch(RAW);
      expect(text, reason).not.toContain("undefined");
    }
  });
});
