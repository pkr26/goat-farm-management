/**
 * animals-fu-01 independent verification (round 1): the day-45 release duty
 * names where each goat really goes, from every payload shape the board can
 * receive.
 *
 * The server sends `destinations` (the pens the main text names: FOUNDATION
 * and/or MALE_KIDS by sex, or the one pen a batch nobody leaves by sex goes
 * to) and `exceptions` ([{tag, bucket}], every goat placed elsewhere; no
 * count since remediation r1). Whatever the shape, the tablet must never show a raw
 * pen code or a template brace, must always name each exception's pen in the
 * reader's language, and must never say a pen the release will not use.
 */

import { describe, expect, it } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { TE_PEN } from "@/lib/i18n/te-glossary";

import {
  isReleaseDuty,
  releaseExceptions,
  releaseExceptionsList,
  releasePens,
  resolveTaskTitle,
  type TaskTitleSource,
} from "./task-title";

const STEP = "Day 45: 10% zinc sulfate footbath → ";
const TE_STEP = "రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ";
const RAW_PEN_CODE =
  /\b(FOUNDATION|MALE_KIDS|FEMALE_KIDS|RECOVERY|QUARANTINE|PREGNANCY_EARLY|PREGNANCY_LATE|DELIVERY)\b/;
const RELEASE_PENS = [
  "FOUNDATION",
  "MALE_KIDS",
  "FEMALE_KIDS",
  "PREGNANCY_EARLY",
  "PREGNANCY_LATE",
  "DELIVERY",
  "RECOVERY",
] as const;

function duty(
  args: Record<string, unknown>,
  titleKey: string | null = "quarantine_release",
  title = `[Batch #12] ${STEP}release to FOUNDATION`,
): TaskTitleSource {
  return {
    title,
    title_key: titleKey,
    title_args: { batch_id: 12, day: 45, due_date: "2026-12-30", ...args },
    purchase_batch_id: 12,
  };
}

describe("the release text names each pen in the reader's language", () => {
  it.each(RELEASE_PENS)("names %s as an exception without a raw code, in en and te", (pen) => {
    const release = duty({
      destinations: pen === "FOUNDATION" ? ["MALE_KIDS"] : ["FOUNDATION"],
      exceptions: [{ tag: "B12-02", bucket: pen }],
    });
    const en = resolveTaskTitle(release, "en");
    const te = resolveTaskTitle(release, "te");
    expect(en).toContain(`; except: B12-02 → ${enumLabel("bucket", pen, "en")}`);
    expect(te).toContain(`; ఇవి తప్ప: B12-02 → ${enumLabel("bucket", pen, "te")}`);
    for (const rendered of [en, te]) {
      expect(rendered).not.toMatch(RAW_PEN_CODE);
      expect(rendered).not.toMatch(/[{}]/);
    }
    expect(te).not.toContain("except");
  });

  it.each(RELEASE_PENS.filter((pen) => pen !== "MALE_KIDS"))(
    "names %s as the one pen of a batch nobody leaves by sex",
    (pen) => {
      const release = duty({ destinations: [pen] });
      expect(resolveTaskTitle(release, "en")).toBe(
        `[Batch #12] ${STEP}release to the ${enumLabel("bucket", pen, "en")} pen`,
      );
      const te = resolveTaskTitle(release, "te");
      expect(te).toBe(
        `[బ్యాచ్ #12] ${TE_STEP}${enumLabel("bucket", pen, "te")} ${TE_PEN.to} విడుదల`,
      );
      expect(te).not.toMatch(RAW_PEN_CODE);
    },
  );
});

describe("the key never overrules the pens the server read", () => {
  it("a male-keyed batch whose goats now go to Foundation reads the female text", () => {
    // A sex corrected after purchase: the key was frozen at batch creation.
    const release = duty({ destinations: ["FOUNDATION"] }, "quarantine_release_males");
    expect(resolveTaskTitle(release, "en")).toBe(
      `[Batch #12] ${STEP}release to the Foundation pen`,
    );
    expect(resolveTaskTitle(release, "en")).not.toContain("Male kids");
  });

  it("a male batch with an orphaned doeling names Male kids, then her", () => {
    const release = duty(
      { destinations: ["MALE_KIDS"], exceptions: [{ tag: "K-9", bucket: "FEMALE_KIDS" }] },
      "quarantine_release_males",
    );
    expect(resolveTaskTitle(release, "en")).toBe(
      `[Batch #12] ${STEP}release to the Male kids pen; except: K-9 → Female kids`,
    );
    expect(resolveTaskTitle(release, "te")).toBe(
      `[బ్యాచ్ #12] ${TE_STEP}మగ పిల్లల ${TE_PEN.to} విడుదల; ఇవి తప్ప: K-9 → ` +
        enumLabel("bucket", "FEMALE_KIDS", "te"),
    );
  });

  it("a buck and a doe in kid of a sexless batch: Male kids, then her pen", () => {
    const release = duty({
      destinations: ["MALE_KIDS"],
      exceptions: [{ tag: "B12-01", bucket: "PREGNANCY_LATE" }],
    });
    const en = resolveTaskTitle(release, "en");
    expect(en).toBe(
      `[Batch #12] ${STEP}release to the Male kids pen; except: B12-01 → Pregnancy B`,
    );
    expect(en).not.toContain("Foundation");
  });

  it("an older payload's own bucket still wins, and the exceptions still follow", () => {
    const release = duty({
      bucket: "FOUNDATION",
      destinations: ["MALE_KIDS"],
      exceptions: [{ tag: "B12-03", bucket: "DELIVERY" }],
    });
    expect(resolveTaskTitle(release, "en")).toBe(
      `[Batch #12] ${STEP}release to the Foundation pen; except: B12-03 → Delivery`,
    );
  });

  it("an unreadable pen list falls back to the key's pen, and the exceptions still follow", () => {
    const release = duty({
      destinations: ["BREEDING"],
      exceptions: [{ tag: "B12-03", bucket: "DELIVERY" }],
    });
    expect(resolveTaskTitle(release, "en")).toBe(
      `[Batch #12] ${STEP}release to the Foundation pen; except: B12-03 → Delivery`,
    );
  });
});

describe("payloads the client must not trust", () => {
  it("shows a keyless release exactly as the server wrote it, with no second clause", () => {
    const title = `[Batch #12] ${STEP}release to FOUNDATION; except: B12-02 -> DELIVERY`;
    const release = duty(
      { destinations: ["FOUNDATION"], exceptions: [{ tag: "B12-02", bucket: "DELIVERY" }] },
      null,
      title,
    );
    expect(resolveTaskTitle(release, "en")).toBe(title);
    expect(resolveTaskTitle(release, "te")).toBe(title);
  });

  it.each<[string, unknown]>([
    ["a fraction", 2.5],
    ["a string", "3"],
    ["infinity", Number.POSITIVE_INFINITY],
    ["NaN", Number.NaN],
    ["zero", 0],
    ["a boolean", true],
  ])("ignores an exceptions_more that is %s", (_label, more) => {
    const release = duty({
      destinations: ["FOUNDATION"],
      exceptions: [{ tag: "B12-02", bucket: "DELIVERY" }],
      exceptions_more: more,
    });
    expect(resolveTaskTitle(release, "en")).toBe(
      `[Batch #12] ${STEP}release to the Foundation pen; except: B12-02 → Delivery`,
    );
  });

  it("renders no clause when every listed item is malformed, whatever count rides along", () => {
    // remediation r1: the server names every goat and sends no count; a
    // nameless "+4 more" would leave goats to the main text (the r1 finding).
    const release = duty({
      destinations: ["FOUNDATION"],
      exceptions: [null, { tag: "", bucket: "DELIVERY" }, { tag: "B12-02", bucket: 5 }],
      exceptions_more: 4,
    });
    expect(resolveTaskTitle(release, "en")).toBe(
      `[Batch #12] ${STEP}release to the Foundation pen`,
    );
    expect(resolveTaskTitle(release, "te")).toBe(
      `[బ్యాచ్ #12] ${TE_STEP}ఫౌండేషన్ ${TE_PEN.to} విడుదల`,
    );
  });

  it("keeps the server's order of the exceptions", () => {
    const list = releaseExceptionsList(
      {
        exceptions: [
          { tag: "B12-09", bucket: "DELIVERY" },
          { tag: "B12-02", bucket: "RECOVERY" },
        ],
      },
      "en",
    );
    expect(list).toBe("B12-09 → Delivery, B12-02 → Recovery");
  });

  it("puts no exceptions on a pregnancy pen-move duty that happens to carry the arg", () => {
    const move: TaskTitleSource = {
      title: "Move B12-02 to DELIVERY",
      title_key: "move_to_delivery",
      title_args: { tag: "B12-02", exceptions: [{ tag: "B12-05", bucket: "RECOVERY" }] },
    };
    expect(resolveTaskTitle(move, "en")).not.toContain("B12-05");
    expect(resolveTaskTitle(move, "te")).not.toContain("B12-05");
  });
});

describe("the batch page's helpers", () => {
  it("recognises the release by its key, or by its shape when it has none", () => {
    expect(isReleaseDuty({ title_key: "quarantine_release" })).toBe(true);
    expect(isReleaseDuty({ title_key: "quarantine_release_males" })).toBe(true);
    expect(isReleaseDuty({ title_key: "quarantine_rest", category: "BUCKET_MOVE" })).toBe(false);
    expect(
      isReleaseDuty({
        title_key: null,
        category: "BUCKET_MOVE",
        auto_generated: true,
        purchase_batch_id: 12,
      }),
    ).toBe(true);
    // A schedule row (no attribution fields) of the batch.
    expect(isReleaseDuty({ title_key: null, category: "BUCKET_MOVE" })).toBe(true);
    expect(
      isReleaseDuty({
        title_key: null,
        category: "BUCKET_MOVE",
        auto_generated: false,
        purchase_batch_id: 12,
      }),
    ).toBe(false);
    expect(
      isReleaseDuty({
        title_key: null,
        category: "BUCKET_MOVE",
        auto_generated: true,
        purchase_batch_id: null,
      }),
    ).toBe(false);
    expect(isReleaseDuty({ title_key: null, category: "QUARANTINE" })).toBe(false);
  });

  it("reads the pens of a keyless release from its payload", () => {
    expect(releasePens({ title_key: null, title_args: { destinations: ["MALE_KIDS"] } })).toEqual([
      "MALE_KIDS",
    ]);
    expect(releasePens({ title_key: null, title_args: {} })).toEqual(["FOUNDATION"]);
    expect(
      releasePens({ title_key: "quarantine_release", title_args: { destinations: ["RECOVERY"] } }),
    ).toEqual(["RECOVERY"]);
  });

  it("reads no exceptions from a payload that names none", () => {
    expect(releaseExceptions(null)).toBeUndefined();
    expect(releaseExceptions({ exceptions: [] })).toBeUndefined();
    expect(releaseExceptions({ exceptions: [], exceptions_more: 0 })).toBeUndefined();
  });
});
