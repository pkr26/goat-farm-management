/**
 * duties-fu-03: the tablet's own sentence for the weighing round refused for
 * missing weights (worker.weighingNeedsWeights) reaches the native-speaker
 * review in the refusals section, right after the web board's sentence for
 * the same refusal, with a flag on what the Mover must take from it.
 */

import { describe, expect, it } from "vitest";

import en from "./en";
import te from "./te";
import { NATIVE_REVIEW_FLAGS, NATIVE_REVIEW_REFUSAL_KEYS, reviewSections } from "./review-packet";

describe("worker.weighingNeedsWeights in the review packet (duties-fu-03)", () => {
  it("sits in the refusals section beside the web board's sentence", () => {
    const web = NATIVE_REVIEW_REFUSAL_KEYS.indexOf("serverErrors.weighingNeedsWeights");
    expect(web).toBeGreaterThanOrEqual(0);
    expect(NATIVE_REVIEW_REFUSAL_KEYS[web + 1]).toBe("worker.weighingNeedsWeights");
    const refusals = reviewSections().find((section) => section.title === "Health and duty refusals");
    const row = refusals?.rows.find((candidate) => candidate.key === "worker.weighingNeedsWeights");
    expect(row).toEqual(
      expect.objectContaining({
        en: en["worker.weighingNeedsWeights"],
        te: te["worker.weighingNeedsWeights"],
      }),
    );
    expect(refusals?.about).toContain("worker.weighingNeedsWeights");
  });

  it("is flagged for the reviewer, quoting the Done button and the weigh sheet", () => {
    const flags = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === "worker.weighingNeedsWeights");
    expect(flags).toHaveLength(1);
    const [flag] = flags;
    expect(te["worker.weighingNeedsWeights"]).toContain(flag!.watch!);
    expect(flag!.note).toContain("duties-fu-03");
    expect(flag!.note).toContain(te["worker.complete"]);
    expect(flag!.note).toContain("బరువుల కాగితం");
  });
});
