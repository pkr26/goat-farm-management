/**
 * animals-fu-01: the day-45 release duty names where each goat really goes.
 *
 * breeding-01 places a doe bought in kid by her gestation day (Pregnancy A,
 * Pregnancy B, or Delivery from day 135) and a dam that kidded in
 * quarantine, with her kids, in Recovery. The duty used to name only
 * Foundation / Male kids, so the crew penned a doe due in days among the
 * doelings. The server now sends `title_args.exceptions` ([{tag, bucket}],
 * every goat placed elsewhere, never a count) and, when nobody goes by sex,
 * a single destination pen of its own. The tablet must say the same
 * in both languages: "; except: B12-02 → Delivery".
 */

import { describe, expect, it } from "vitest";

import {
  releaseDestinations,
  releaseExceptions,
  resolveTaskTitle,
  type TaskTitleSource,
} from "./task-title";

const STEP = "Day 45: 10% zinc sulfate footbath → ";
const TE_STEP = "రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ";

function releaseDuty(
  destinations: string[],
  extra: Record<string, unknown> = {},
  titleKey = "quarantine_release",
): TaskTitleSource {
  return {
    title: `[Batch #12] ${STEP}release to FOUNDATION; except: B12-02 -> DELIVERY`,
    title_key: titleKey,
    title_args: { batch_id: 12, day: 45, due_date: "2026-12-30", destinations, ...extra },
    purchase_batch_id: 12,
  };
}

const DUE_DOE = releaseDuty(["FOUNDATION"], {
  exceptions: [{ tag: "B12-02", bucket: "DELIVERY" }],
});

describe("the release names each goat placed outside its main pens", () => {
  it("names the doe due to kid and her pen after the pens, in English", () => {
    expect(resolveTaskTitle(DUE_DOE, "en")).toBe(
      `[Batch #12] ${STEP}release to the Foundation pen; except: B12-02 → Delivery`,
    );
  });

  it("names her in Telugu with the pen's Telugu label", () => {
    expect(resolveTaskTitle(DUE_DOE, "te")).toBe(
      `[బ్యాచ్ #12] ${TE_STEP}ఫౌండేషన్ దొడ్డికి విడుదల; ఇవి తప్ప: B12-02 → ప్రసూతి`,
    );
  });

  it("names a dam that kidded in quarantine and her kids for Recovery, after both pens of a mixed batch", () => {
    const duty = releaseDuty(["FOUNDATION", "MALE_KIDS"], {
      exceptions: [
        { tag: "B12-04", bucket: "RECOVERY" },
        { tag: "K-7", bucket: "RECOVERY" },
      ],
    });
    expect(resolveTaskTitle(duty, "en")).toBe(
      `[Batch #12] ${STEP}females to the Foundation pen, males to the Male kids pen; ` +
        "except: B12-04 → Recovery, K-7 → Recovery",
    );
    expect(resolveTaskTitle(duty, "te")).toContain("; ఇవి తప్ప: B12-04 → కోలుకునే దశ, K-7 → కోలుకునే దశ");
  });

  it("names every goat the server lists, however many", () => {
    const tags = Array.from({ length: 14 }, (_, n) => `B12-${String(n + 1).padStart(2, "0")}`);
    const duty = releaseDuty(["FOUNDATION"], {
      exceptions: tags.map((tag) => ({ tag, bucket: "PREGNANCY_LATE" })),
    });
    expect(resolveTaskTitle(duty, "en")).toBe(
      `[Batch #12] ${STEP}release to the Foundation pen; except: ` +
        tags.map((tag) => `${tag} → Pregnancy B`).join(", "),
    );
    const te = resolveTaskTitle(duty, "te");
    for (const tag of tags) expect(te).toContain(`${tag} → గర్భం B`);
    expect(te).not.toContain("మరో");
  });

  it("names a single pen nobody goes to by sex (a batch of one doe in kid)", () => {
    const duty = releaseDuty(["PREGNANCY_LATE"]);
    expect(resolveTaskTitle(duty, "en")).toBe(`[Batch #12] ${STEP}release to the Pregnancy B pen`);
    expect(resolveTaskTitle(duty, "te")).toBe(`[బ్యాచ్ #12] ${TE_STEP}గర్భం B దొడ్డికి విడుదల`);
  });

  it("leaves a plain batch exactly as before", () => {
    const plain = releaseDuty(["FOUNDATION"]);
    expect(resolveTaskTitle(plain, "en")).toBe(`[Batch #12] ${STEP}release to the Foundation pen`);
    expect(resolveTaskTitle(plain, "en")).not.toContain("except");
    expect(resolveTaskTitle(plain, "te")).not.toContain("తప్ప");
  });

  it("never re-reads a tag as a template, and skips malformed items", () => {
    const duty = releaseDuty(["FOUNDATION"], {
      exceptions: [
        { tag: "{batch_id}", bucket: "DELIVERY" },
        { tag: "  ", bucket: "DELIVERY" },
        { tag: 7, bucket: "DELIVERY" },
        { tag: "G-1" },
        "G-2",
      ],
    });
    expect(resolveTaskTitle(duty, "en")).toBe(
      `[Batch #12] ${STEP}release to the Foundation pen; except: {batch_id} → Delivery`,
    );
  });

  it("puts nothing after a duty that is not the release", () => {
    const other: TaskTitleSource = {
      title: "[Batch #12] Day 4: deworm",
      title_key: "quarantine_deworm",
      title_args: { batch_id: 12, exceptions: [{ tag: "G-1", bucket: "DELIVERY" }] },
    };
    expect(resolveTaskTitle(other, "en")).not.toContain("G-1");
  });
});

describe("releaseDestinations and releaseExceptions read the payload", () => {
  it("accepts the pregnancy, delivery, recovery and kid pens", () => {
    for (const pen of [
      "FOUNDATION",
      "MALE_KIDS",
      "PREGNANCY_EARLY",
      "PREGNANCY_LATE",
      "DELIVERY",
      "RECOVERY",
      "FEMALE_KIDS",
    ]) {
      expect(releaseDestinations({ destinations: [pen] }), pen).toEqual([pen]);
    }
    expect(releaseDestinations({ destinations: ["MALE_KIDS", "FOUNDATION"] })).toEqual([
      "FOUNDATION",
      "MALE_KIDS",
    ]);
  });

  it("refuses an unknown pen or a pair the server never sends", () => {
    expect(releaseDestinations({ destinations: ["BREEDING"] })).toBeUndefined();
    expect(releaseDestinations({ destinations: ["DELIVERY", "FOUNDATION"] })).toBeUndefined();
    expect(releaseDestinations({ destinations: [] })).toBeUndefined();
  });

  it("keeps the well-formed exceptions in the server's order", () => {
    expect(
      releaseExceptions({
        exceptions: [
          { tag: " B12-09 ", bucket: "DELIVERY" },
          { tag: "", bucket: "RECOVERY" },
          { tag: "B12-02", bucket: "RECOVERY" },
        ],
      }),
    ).toEqual([
      { tag: "B12-09", bucket: "DELIVERY" },
      { tag: "B12-02", bucket: "RECOVERY" },
    ]);
    expect(releaseExceptions({ exceptions: "B12-02" })).toBeUndefined();
    expect(releaseExceptions({})).toBeUndefined();
  });
});
