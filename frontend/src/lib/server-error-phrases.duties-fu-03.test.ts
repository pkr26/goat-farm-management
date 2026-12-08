/**
 * duties-fu-03: isWeighingNeedsWeightsRefusal recognises the weighing round's
 * "no weights yet" 409 by its byte-exact detail (backend api/tasks.py
 * WEIGHING_NEEDS_WEIGHTS_DETAIL; it carries no reason code), so the tablet can
 * answer it with its own sentence and the web board can leave out the retry.
 */

import { describe, expect, it } from "vitest";

import { isWeighingNeedsWeightsRefusal, mapServerError } from "./server-error-phrases";

const DETAIL =
  "Record the weights first (animal page › Record weight), or skip this round with a reason";

describe("isWeighingNeedsWeightsRefusal (duties-fu-03)", () => {
  it("recognises the exact detail, which the web board still maps to its own sentence", () => {
    expect(isWeighingNeedsWeightsRefusal(DETAIL)).toBe(true);
    expect(mapServerError((key) => key, DETAIL, 409, "LIFECYCLE_CONFLICT")).toBe(
      "serverErrors.weighingNeedsWeights",
    );
  });

  it("does not take a look-alike or another refusal for it", () => {
    for (const detail of [
      DETAIL.replace("›", ">"),
      `${DETAIL}.`,
      DETAIL.toLowerCase(),
      "Task is not pending",
      "",
    ]) {
      expect(isWeighingNeedsWeightsRefusal(detail), detail).toBe(false);
    }
  });
});
