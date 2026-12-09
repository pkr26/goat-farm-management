/**
 * feeding-fu-03, independent verification (written by the tester, not the
 * implementer): the Telugu native-review packet picks up batch 4's late
 * clusters and this cluster's two hints.
 *
 * BATCH_4_LATE is the set of te.ts keys that `git diff 6704fe4f 6af5973a --
 * frontend/src/lib/i18n/te.ts` adds or changes (taken by the tester from the
 * diff itself, including the three multi-line values whose key line did not
 * change), less the two taskGen.feed_reorder_group titles, which the duty
 * titles section already lists.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import te from "./te";
import {
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  REVIEW_PACKET_PATH,
  markdownCell,
  reviewSections,
} from "./review-packet";

const FRONTEND = join(import.meta.dirname, "..", "..", "..");
const PACKET = readFileSync(join(FRONTEND, "..", REVIEW_PACKET_PATH), "utf8");
const SECTIONS = reviewSections();
const ROWS = SECTIONS.flatMap((section) => section.rows);
const TE = te as Partial<Record<MessageKey, string>>;

const BATCH_4_LATE: readonly MessageKey[] = [
  "feeding.correct.description",
  "feeding.correct.onlyCancel",
  "feeding.correct.original",
  "feeding.correct.submit",
  "feeding.correct.title",
  "feeding.dispensedToast",
  "feeding.entry.correct",
  "feeding.entry.summary",
  "feeding.entry.undo",
  "feeding.entry.voided",
  "feeding.log.col.actions",
  "feeding.overPlan.change",
  "feeding.overPlan.confirm",
  "feeding.overPlan.yes",
  "feeding.ration.idleDescription",
  "feeding.ration.statusAutomatic",
  "feeding.void.cancelling",
  "feeding.void.confirm",
  "feeding.void.defaultReason",
  "feeding.void.description",
  "feeding.void.keep",
  "feeding.void.reasonLabel",
  "feeding.void.reasonRequired",
  "feeding.void.title",
  "feeding.void.toast",
  "feedingInventory.cardMeta",
  "feedingInventory.cardMetaNoAlerts",
  "feedingInventory.col.reorderAt",
  "feedingInventory.lowFilter.empty",
  "feedingInventory.lowFilter.showAll",
  "feedingInventory.lowFilter.showing",
  "feedingInventory.priceHint",
  "feedingInventory.reorder.edit",
  "feedingInventory.reorder.editAria",
  "feedingInventory.reorder.hint",
  "feedingInventory.reorder.label",
  "feedingInventory.reorder.noAlerts",
  "feedingInventory.reorder.offToast",
  "feedingInventory.reorder.save",
  "feedingInventory.reorder.savedToast",
  "feedingInventory.reorder.saving",
  "feedingInventory.reorder.title",
  "feedingInventory.validation.levelGrams",
  "feedingInventory.validation.levelMax",
  "feedingInventory.validation.levelPositive",
  "feedingInventory.validation.levelRequired",
  "serverErrors.feedPriceNeedsFinance",
  "serverErrors.feedingAlreadyCancelled",
  "serverErrors.feedingVoidNotAllowed",
  "tasks.feedStockAutoClosed",
  "tasks.openStock",
  "worker.loadFailed.description",
  "worker.loadFailed.title",
];

/** This cluster's own changed strings. */
const FEEDING_FU_03: readonly MessageKey[] = ["feedingInventory.addStockHint", "feedingInventory.priceHint"];

const BUTTONS = {
  "feeding.entry.undo": "రద్దు చేయి",
  "feeding.entry.correct": "సరిచేయి",
  "common.cancel": "రద్దు చేయి",
  "common.retry": "మళ్ళీ ప్రయత్నించు",
} as const satisfies Partial<Record<MessageKey, string>>;

function rowsFor(key: string) {
  return ROWS.filter((row) => row.key === key);
}

function packetRowLines(key: string): string[] {
  return PACKET.split("\n").filter((line) => line.startsWith(`| \`${key}\` |`));
}

describe("feeding-fu-03 (independent): the packet carries batch 4's late strings", () => {
  it("lists each of them, and this cluster's two hints, exactly once, flagged, with today's Telugu", () => {
    for (const key of [...BATCH_4_LATE, ...FEEDING_FU_03]) {
      expect(NATIVE_REVIEW_EXTRA_KEYS, key).toContain(key);
      const rows = rowsFor(key);
      expect(rows, key).toHaveLength(1);
      expect(rows[0]!.te, key).toBe(TE[key]);
      expect(rows[0]!.en, key).toBe(en[key]);
      expect(rows[0]!.flags.length, key).toBeGreaterThan(0);
      // The committed Markdown holds the same row once, with the live text.
      const lines = packetRowLines(key);
      expect(lines, key).toHaveLength(1);
      expect(lines[0], key).toContain(` | ${markdownCell(en[key])} | ${markdownCell(TE[key]!)} | `);
    }
  });

  it("lists every packet key once across all sections", () => {
    const seen = new Map<string, number>();
    for (const row of ROWS) seen.set(row.key, (seen.get(row.key) ?? 0) + 1);
    const repeated = [...seen].filter(([, count]) => count > 1).map(([key]) => key);
    expect(repeated).toEqual([]);
    expect(new Set(NATIVE_REVIEW_EXTRA_KEYS).size).toBe(NATIVE_REVIEW_EXTRA_KEYS.length);
  });

  it("keeps the two feed-reorder duty titles in the duty titles section only", () => {
    const dutyTitles = SECTIONS[0]!;
    for (const key of ["taskGen.feed_reorder_group", "taskGen.feed_reorder_group_one"]) {
      expect(dutyTitles.rows.map((row) => row.key), key).toContain(key);
      expect(rowsFor(key), key).toHaveLength(1);
    }
  });

  it("states the right row and flag totals in the committed header", () => {
    const flagged = ROWS.filter((row) => row.flags.length > 0).length;
    expect(PACKET).toContain(`${ROWS.length} rows, ${flagged} flagged.`);
  });
});

describe("feeding-fu-03 (independent): the reviewer's three questions", () => {
  it("(a) puts the four plain-imperative buttons together and leaves their Telugu as it was", () => {
    for (const [key, value] of Object.entries(BUTTONS) as [keyof typeof BUTTONS, string][]) {
      expect(TE[key], key).toBe(value);
      const flags = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key && flag.note.includes("Button register"));
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBe(value);
      for (const other of Object.keys(BUTTONS)) expect(flags[0]!.note, `${key} -> ${other}`).toContain(other);
      expect(packetRowLines(key)[0], key).toContain("Button register");
    }
  });

  it("(b) flags the kilo verb agreement on the cancel toast, watching the verb that is there", () => {
    const flag = NATIVE_REVIEW_FLAGS.find(
      (entry) => entry.key === "feeding.void.toast" && entry.note.includes("Verb agreement"),
    );
    expect(flag).toBeDefined();
    expect(TE["feeding.void.toast"]).toContain("కిలోలు");
    expect(TE["feeding.void.toast"]).toContain(flag!.watch!);
    expect(flag!.watch).toBe("చేరింది");
  });

  it("(c) flags both hints with what the reader must take from them", () => {
    for (const key of FEEDING_FU_03) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("feeding-fu-03"),
      );
      expect(flags.length, key).toBeGreaterThan(0);
      for (const flag of flags) {
        if (flag.watch !== undefined) expect(TE[key], key).toContain(flag.watch);
        expect(flag.note, key).toContain("ఆర్థికం");
      }
    }
  });

  it("watches only Telugu that each flagged batch-4 value still holds", () => {
    const keys = new Set<string>([...BATCH_4_LATE, ...FEEDING_FU_03, ...Object.keys(BUTTONS)]);
    for (const flag of NATIVE_REVIEW_FLAGS) {
      if (!keys.has(flag.key) || flag.watch === undefined) continue;
      expect(TE[flag.key as MessageKey], flag.key).toContain(flag.watch);
    }
  });
});
