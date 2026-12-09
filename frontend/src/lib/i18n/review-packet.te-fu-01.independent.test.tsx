/**
 * te-fu-01 independent verification (round 1): the Telugu native-review
 * packet, read the way the reviewer reads it.
 *
 * The implementer's own tests compare the committed packet with the builder's
 * output. These read docs/i18n/telugu-review-packet.md itself, parse its
 * tables, and check each row against the catalogs and against sources the
 * builder does not use (the generated API enums, the spec's key families, the
 * per-cluster lists of Telugu strings the hfu clusters wrote). They also
 * change a catalog string in a mocked module graph and confirm the committed
 * packet no longer matches a fresh build: a new or changed string cannot
 * skip the review.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

import { StatusChangeInMortalityCauseCode } from "@/api/generated/models/statusChangeInMortalityCauseCode";
import { TaskOutCategory } from "@/api/generated/models/taskOutCategory";
import { enumLabel, type EnumKind } from "@/lib/enum-labels";

import en, { type MessageKey } from "./en";
import te from "./te";

const EN = en as Readonly<Record<MessageKey, string>>;
const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN_KEYS = Object.keys(EN) as MessageKey[];

const REPO = join(import.meta.dirname, "..", "..", "..", "..");
const PACKET_TEXT = readFileSync(join(REPO, "docs", "i18n", "telugu-review-packet.md"), "utf8");
const NO_TELUGU = "—";

interface ParsedRow {
  key: string;
  en: string;
  te: string;
  flag: string;
  section: string;
}

/** Splits one Markdown table row on its unescaped pipes and undoes the
 * cell escaping (a backslash before any character stands for that character). */
function parseRow(line: string, section: string): ParsedRow {
  const cells = line.split(/(?<!\\)\|/).slice(1, -1);
  expect(cells.length, line).toBe(4);
  const [key, english, telugu, flag] = cells.map((cell) => cell.trim());
  const unescape = (text: string) => text.replace(/\\(.)/g, "$1");
  return {
    key: key!.replace(/^`|`$/g, ""),
    en: unescape(english!),
    te: unescape(telugu!),
    flag: unescape(flag!),
    section,
  };
}

function parsePacket(text: string): ParsedRow[] {
  const rows: ParsedRow[] = [];
  let section = "";
  for (const line of text.split("\n")) {
    if (line.startsWith("## ")) section = line.slice(3);
    if (line.startsWith("| `")) rows.push(parseRow(line, section));
  }
  return rows;
}

const ROWS = parsePacket(PACKET_TEXT);
const ROW = new Map(ROWS.map((row) => [row.key, row]));

function rowOf(key: string): ParsedRow {
  const row = ROW.get(key);
  expect(row, `${key} is not in the packet`).toBeDefined();
  return row!;
}

/** A catalog value as one table cell: newlines fold to one space, and the
 * cell's own padding drops any leading or trailing space. */
function oneLine(text: string): string {
  return text.replace(/\s*\r?\n\s*/g, " ").trim();
}

// te-fu-03 added the animal status family and the deworming record type
// (status, eventType) to the packet's enum rows.
const ENUM_KINDS: readonly EnumKind[] = ["taskCategory", "mortalityCause", "status", "eventType"];

function enumParts(key: string): [EnumKind, string] | null {
  const dot = key.indexOf(".");
  const kind = key.slice(0, dot) as EnumKind;
  return ENUM_KINDS.includes(kind) ? [kind, key.slice(dot + 1)] : null;
}

/** Every Telugu string the hfu clusters of this run added or rewrote, by
 * cluster (from each cluster's sign-off list and its te.ts diff). */
const HFU_TELUGU_KEYS: Readonly<Record<string, readonly MessageKey[]>> = {
  "hfu-02": [
    "taskGen.quarantine_release_catch_up_round",
    "health.round.quarantineNote",
    "health.round.quarantineNoteOne",
    "health.round.quarantineNoteClosed",
    "health.round.quarantineNoteClosedOne",
    "health.round.quarantineNoteLater",
    "health.round.quarantineNoteLaterOne",
  ],
  "hfu-04": [
    "serverErrors.quarantineRoundAddition",
    "health.round.explainer",
    "health.round.add",
    "health.round.addAnimal",
    "health.round.youngStockNoteOne",
    "health.round.youngStockNoteGap",
    "health.round.youngStockNoteGapOne",
    "health.round.alsoAskedBy",
    "health.round.quarantineAddWarning",
    "health.round.quarantineAddWarningLater",
    "health.round.quarantineAddConfirm",
  ],
  "hfu-07": ["health.round.targetLeft"],
  "hfu-10": [
    "health.form.penSetProgress",
    "health.form.penSetProgressOpen",
    "health.form.penSetRecordedNote",
    "health.form.alreadyRecordedLeftOut",
    "health.form.alreadyRecordedLeftOutOne",
    "health.form.alreadyRecordedLeftOutOpen",
    "health.form.includeSameDayRepeats",
    "health.validation.productForPenSets",
    "health.validation.repeatPenTooLarge",
    "serverErrors.sameDayRepeat",
  ],
  "hfu-13": [
    "health.round.quarantineNote",
    "health.round.quarantineNoteOne",
    "health.round.quarantineAddWarning",
  ],
  "hfu-16": [
    "health.form.nextDueShortWarning",
    "health.form.nextDueShortWarningOne",
    "health.form.nextDueShortWarningRepeat",
    "health.form.nextDueShortWarningRepeatOne",
    "health.form.nextDueShortConfirm",
    "health.form.givenBeforePurchase",
    "health.form.givenBeforePurchaseHint",
    "health.validation.beforePurchaseOnlyDose",
    "serverErrors.nextDueShortGap",
    "serverErrors.healthBeforePurchase",
    "serverErrors.healthBeforePurchaseOther",
  ],
  "hfu-17": [
    "health.form.alreadyDosedLeftOut",
    "health.form.alreadyDosedMarked",
    "health.form.alreadyDosedAll",
    "health.form.closeDutyAlreadyDosed",
    "health.toast.dutyClosedAlreadyDosed",
    "serverErrors.nothingLeftToRecord",
    "health.round.alsoAskedByBatch",
    "health.round.alsoAskedByBatchCombined",
    "health.round.quarantineAddOverlap",
  ],
};

/** The Telugu strings te-fu-01 itself changed. */
const TE_FU_01_CHANGED: readonly MessageKey[] = [
  "taskGen.birthing_kit_check",
  "taskGen.move_to_pregnancy_late",
  "taskGen.young_stock_first_dose_round",
  "purchases.dialog.createAnimalsHint",
  "kidding.history.colostrumYes",
  "kidding.history.colostrumNo",
  "health.round.finishPendingChange",
  "pagination.records",
  "breeding.ultrasoundRedirect.description",
  "simulation.event.class.femaleWeaner",
  "simulation.event.class.maleWeaner",
  "simulation.token.weaner",
  "simulation.token.weaners",
  "simulation.token.weaning",
  "planner.stage.femaleWeaners",
  "planner.stage.maleWeaners",
];

describe("the committed packet, read as the reviewer reads it", () => {
  it("shows each row's English and Telugu exactly as the catalogs hold them", () => {
    expect(ROWS.length).toBeGreaterThan(150);
    const wrong: string[] = [];
    for (const row of ROWS) {
      const parts = enumParts(row.key);
      let english: string;
      let telugu: string;
      if (parts !== null) {
        const [kind, code] = parts;
        english = enumLabel(kind, code, "en");
        const label = enumLabel(kind, code, "te");
        // A code with no Telugu label falls back to its English one.
        telugu = label === english && row.te === NO_TELUGU ? NO_TELUGU : label;
      } else {
        expect(EN_KEYS, row.key).toContain(row.key);
        english = oneLine(EN[row.key as MessageKey]);
        const value = TE[row.key as MessageKey];
        telugu = value === undefined ? NO_TELUGU : oneLine(value);
      }
      if (row.en !== english) wrong.push(`${row.key} en: ${row.en} ≠ ${english}`);
      if (row.te !== telugu) wrong.push(`${row.key} te: ${row.te} ≠ ${telugu}`);
    }
    expect(wrong).toEqual([]);
  });

  it("lists every key once", () => {
    const keys = ROWS.map((row) => row.key);
    expect(keys.filter((key, index) => keys.indexOf(key) !== index)).toEqual([]);
  });

  it("states the row and flag counts the tables actually hold", () => {
    const flagged = ROWS.filter((row) => row.flag !== "").length;
    expect(PACKET_TEXT).toContain(`${ROWS.length} rows, ${flagged} flagged.`);
  });

  it("covers every key family the spec names, counted from the catalog", () => {
    const families = ["taskGen.", "health.round.", "health.form.chunk", "health.form.penSet", "health.void.", "kidding.history."];
    const expected = EN_KEYS.filter((key) => families.some((prefix) => key.startsWith(prefix)));
    expect(expected.filter((key) => key.startsWith("taskGen.")).length).toBeGreaterThan(60);
    expect(expected.filter((key) => !ROW.has(key))).toEqual([]);
    expect(rowOf("tasks.batchDutyTitle").section).toBe("1. Duty titles");
    // Every generated duty title sits in the duty-title section.
    for (const key of EN_KEYS.filter((k) => k.startsWith("taskGen."))) {
      expect(rowOf(key).section, key).toBe("1. Duty titles");
    }
  });

  it("covers every duty category and cause of death the API can send", () => {
    // The generated API enums, not the label maps the builder walks: a code
    // the backend adds without a label must still reach the reviewer.
    for (const code of Object.values(TaskOutCategory)) {
      expect(rowOf(`taskCategory.${code}`).section).toBe("7. Duty categories");
    }
    for (const code of Object.values(StatusChangeInMortalityCauseCode)) {
      if (code === null) continue;
      expect(rowOf(`mortalityCause.${code}`).section).toBe("8. Mortality causes");
    }
  });

  it("covers the sentences a worker reads when a health record or a duty is refused", () => {
    for (const key of [
      "serverErrors.notAssigned",
      "serverErrors.taskNotPending",
      "serverErrors.useLinkedForm",
      "serverErrors.notDueYet",
      "serverErrors.weighingNeedsWeights",
      "serverErrors.alreadyTerminal",
      "serverErrors.quarantineRoundAddition",
      "serverErrors.nothingLeftToRecord",
      "serverErrors.sameDayRepeat",
      "serverErrors.nextDueShortGap",
      "serverErrors.healthBeforePurchase",
      "serverErrors.healthBeforePurchaseOther",
      // Refusals the server mapping answers with health keys.
      "health.round.nothingToStart",
      "health.validation.productForPenSets",
      "health.validation.repeatPenTooLarge",
    ]) {
      rowOf(key);
    }
  });

  it("flags every Telugu string the hfu clusters added or rewrote", () => {
    const unflagged: string[] = [];
    for (const [cluster, keys] of Object.entries(HFU_TELUGU_KEYS)) {
      for (const key of keys) {
        const row = rowOf(key);
        expect(row.te, key).not.toBe(NO_TELUGU);
        if (row.flag === "") unflagged.push(`${cluster}: ${key}`);
      }
    }
    expect(unflagged).toEqual([]);
  });

  it("flags every Telugu string te-fu-01 changed, so the reviewer sees the new words", () => {
    for (const key of TE_FU_01_CHANGED) {
      const row = rowOf(key);
      expect(row.flag, key).toContain("te-fu-01");
      expect(row.te, key).toBe(oneLine(TE[key]!));
    }
  });

  it("flags the spec's suspects in the rows the reviewer reads", () => {
    const suspects: [string, string][] = [
      // The kidding-watch heading and its chip change together.
      ["taskGen.kidding_watch", "పిల్లల గమనింపు"],
      ["taskGen.kidding_watch_due", "పిల్లల గమనింపు"],
      ["taskGen.kidding_watch", "ఈత గమనింపు"],
      ["taskCategory.KIDDING_WATCH", "పిల్లల గమనింపు"],
      ["taskCategory.KIDDING_WATCH", "ఈత గమనింపు"],
      ["taskGen.kidding_watch", "కండరాలు"],
      ["taskGen.kidding_watch", "ligament"],
      ["taskGen.kidding_stall_cleanout", "గడ్డి పరుపు"],
      ["taskGen.quarantine_fmd_vaccine", "నిష్క్రియ రకం"],
      ["taskGen.quarantine_release", "{bucket} కు"],
      ["taskGen.buck_rotation", "అంతఃసంతాన నిర్వహణ"],
      ["taskGen.ectoparasite_spray_round", "బాహ్య పరాన్నజీవి"],
      ["taskGen.wean_kids", "తల్లి మేక → {bucket}"],
      ["kidding.history.colostrumYes", "2 h"],
      ["kidding.history.colostrumYes", "జున్ను పాలు ఇవ్వలేదు"],
      ["kidding.history.colostrumNo", "2 h"],
      ["tasks.batchDutyTitle", "health.log.batchTarget"],
      ["tasks.batchDutyTitle", "purchases.detail.title"],
      ["tasks.batchDutyTitle", "picker.batch.optionLabel"],
    ];
    for (const [key, text] of suspects) expect(rowOf(key).flag, key).toContain(text);
    // The flagged Telugu is still what the row shows.
    expect(rowOf("taskGen.kidding_watch").te).toContain("కండరాలు");
    expect(rowOf("taskGen.buck_rotation").te).toContain("అంతఃసంతాన నిర్వహణ");
    expect(rowOf("taskGen.ectoparasite_spray_round").te).toContain("బాహ్య పరాన్నజీవి");
    expect(rowOf("taskCategory.KIDDING_WATCH").te).toBe("పిల్లల కోసం గమనింపు");
  });

  it("keeps the three batch labels that change with tasks.batchDutyTitle in the packet", () => {
    const batchWord = rowOf("tasks.batchDutyTitle").te.match(/\[(\S+) #/)?.[1];
    expect(batchWord).toBe("బ్యాచ్");
    for (const key of ["health.log.batchTarget", "purchases.detail.title", "picker.batch.optionLabel"]) {
      expect(rowOf(key).te, key).toContain(`${batchWord} #{id}`);
    }
  });

  it("carries the decision-8 gate in the header, before the first table", () => {
    const header = PACKET_TEXT.slice(0, PACKET_TEXT.indexOf("## 1. "));
    for (const phrase of [
      "4 of 5",
      "ISO 17100 5.3.3",
      "360 px",
      "Gboard Telugu",
      "Android",
      "iPad",
      "type a Telugu reason",
      "Enter",
      "nothing posts until the final Enter",
      "onReasonKeyDown",
      "sign-off notes",
      "దొడ్డి",
    ]) {
      expect(header, phrase).toContain(phrase);
    }
  });

  it("shows the sample titles with real pens filled in, never a raw pen code or an open brace", () => {
    const header = PACKET_TEXT.slice(0, PACKET_TEXT.indexOf("## 1. "));
    const samples = header.split("\n").filter((line) => line.startsWith("  - "));
    expect(samples.length).toBeGreaterThanOrEqual(3);
    for (const line of samples) {
      expect(line, line).not.toMatch(/\{[a-z_]+\}/);
      expect(line, line).not.toMatch(/\b(PREGNANCY_LATE|FOUNDATION|RESTING|RECOVERY)\b/);
    }
    expect(header).toContain("దాణా పెంపు");
    expect(header).not.toContain("పశుగ్రాసం పెంపు");
  });
});

describe("a catalog change reaches the packet", () => {
  afterEach(() => {
    vi.doUnmock("./te");
    vi.doUnmock("./en");
    vi.resetModules();
  });

  it("goes stale when a duty title's Telugu changes", async () => {
    vi.resetModules();
    vi.doMock("./te", async (importOriginal) => {
      const actual = await importOriginal<{ default: Record<string, string> }>();
      return {
        ...actual,
        default: { ...actual.default, "taskGen.birthing_kit_check": "జనన కిట్: శుభ్రం చేసిన కత్తెర" },
      };
    });
    const { buildTeluguReviewPacket } = await import("./review-packet");
    const fresh = buildTeluguReviewPacket();
    expect(fresh).not.toBe(PACKET_TEXT);
    const row = parsePacket(fresh).find((candidate) => candidate.key === "taskGen.birthing_kit_check");
    expect(row?.te).toBe("జనన కిట్: శుభ్రం చేసిన కత్తెర");
  });

  it("goes stale when an extra key's Telugu changes", async () => {
    vi.resetModules();
    vi.doMock("./te", async (importOriginal) => {
      const actual = await importOriginal<{ default: Record<string, string> }>();
      return { ...actual, default: { ...actual.default, "simulation.token.weaning": "పాల విడిచడం" } };
    });
    const { buildTeluguReviewPacket } = await import("./review-packet");
    expect(buildTeluguReviewPacket()).not.toBe(PACKET_TEXT);
  });

  it("adds a new duty title, flagged when it has no Telugu yet", async () => {
    vi.resetModules();
    vi.doMock("./en", async (importOriginal) => {
      const actual = await importOriginal<{ default: Record<string, string> }>();
      return {
        ...actual,
        default: { ...actual.default, "taskGen.zz_te_fu_01_probe": "Probe duty: {tag}" },
      };
    });
    const { buildTeluguReviewPacket } = await import("./review-packet");
    const fresh = buildTeluguReviewPacket();
    expect(fresh).not.toBe(PACKET_TEXT);
    const row = parsePacket(fresh).find((candidate) => candidate.key === "taskGen.zz_te_fu_01_probe");
    expect(row).toBeDefined();
    expect(row!.section).toBe("1. Duty titles");
    expect(row!.te).toBe(NO_TELUGU);
    expect(row!.flag).toContain("No Telugu yet");
  });

  it("goes stale when a duty chip's Telugu label changes", async () => {
    vi.resetModules();
    vi.doMock("@/lib/enum-labels", async (importOriginal) => {
      const actual = await importOriginal<typeof import("@/lib/enum-labels")>();
      return {
        ...actual,
        teluguEnumLabel: (kind: EnumKind, code: string) =>
          kind === "taskCategory" && code === "KIDDING_WATCH"
            ? "ఈత గమనింపు"
            : actual.teluguEnumLabel(kind, code),
      };
    });
    try {
      const { buildTeluguReviewPacket } = await import("./review-packet");
      const fresh = buildTeluguReviewPacket();
      expect(fresh).not.toBe(PACKET_TEXT);
      const row = parsePacket(fresh).find((candidate) => candidate.key === "taskCategory.KIDDING_WATCH");
      expect(row?.te).toBe("ఈత గమనింపు");
    } finally {
      vi.doUnmock("@/lib/enum-labels");
    }
  });

  it("shows a dropped Telugu value as missing rather than hiding the row", async () => {
    vi.resetModules();
    vi.doMock("./te", async (importOriginal) => {
      const actual = await importOriginal<{ default: Record<string, string> }>();
      const rest: Record<string, string> = { ...actual.default };
      delete rest["taskGen.buck_rotation"];
      return { ...actual, default: rest };
    });
    const { buildTeluguReviewPacket } = await import("./review-packet");
    const row = parsePacket(buildTeluguReviewPacket()).find(
      (candidate) => candidate.key === "taskGen.buck_rotation",
    );
    expect(row?.te).toBe(NO_TELUGU);
    expect(row?.flag.startsWith("No Telugu yet")).toBe(true);
  });
});
