/**
 * feed-reorder-fu-01, independent tester (verification round 1): the two
 * Buy-feed closing notes reach the Telugu native-review packet.
 *
 * tasks.feedStockAutoClosed changed (it used to claim the stock is above its
 * level) and tasks.feedStockAutoClosedLevel is new. Each must be listed once,
 * flagged for the reviewer with what the manager must take from it, and the
 * committed docs/i18n/telugu-review-packet.md must carry the current Telugu,
 * not the old "కంటే ఎక్కువ ఉంది" line.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import type { MessageKey } from "./en";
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
const ROWS = reviewSections().flatMap((section) => section.rows);
const TE = te as Partial<Record<MessageKey, string>>;

const KEYS: readonly MessageKey[] = ["tasks.feedStockAutoClosed", "tasks.feedStockAutoClosedLevel"];

describe("feed-reorder-fu-01 strings in the native-review packet", () => {
  it.each(KEYS)("lists %s exactly once, with Telugu, flagged for the reviewer", (key) => {
    expect(NATIVE_REVIEW_EXTRA_KEYS.filter((k) => k === key)).toHaveLength(1);
    const rows = ROWS.filter((row) => row.key === key);
    expect(rows).toHaveLength(1);
    const [row] = rows;
    expect(row.te).toBe(TE[key]);
    expect(row.te).toBeTruthy();
    expect(row.flags.join(" ")).toContain("feed-reorder-fu-01");
    expect(row.flags.join(" ")).toContain("No native speaker has read it");
    // Every flag that watches a Telugu fragment still finds it.
    for (const flag of NATIVE_REVIEW_FLAGS.filter((f) => f.key === key)) {
      if (flag.watch !== undefined) expect(TE[key]).toContain(flag.watch);
    }
  });

  it("the committed packet carries the current Telugu of both notes, once each", () => {
    for (const key of KEYS) {
      const value = TE[key];
      expect(value).toBeDefined();
      const lines = PACKET.split("\n").filter((line) => line.startsWith(`| \`${key}\` |`));
      expect(lines).toHaveLength(1);
      expect(lines[0]).toContain(markdownCell(value ?? ""));
    }
  });

  it("no longer offers the old 'stock is above the alert level' line for review as current", () => {
    const neutral = PACKET.split("\n").find((line) =>
      line.startsWith("| `tasks.feedStockAutoClosed` |"),
    );
    expect(neutral).toBeDefined();
    const cells = (neutral ?? "").split(" | ");
    // English and Telugu cells (the note may quote the old wording).
    expect(cells[1]).not.toMatch(/stock is above/i);
    expect(cells[2]).not.toContain("కంటే ఎక్కువ ఉంది");
  });
});
