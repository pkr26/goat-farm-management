/**
 * health-fu-03: a second ET dose within 14 days (backend api/health.py
 * ET_REPEAT_DETAIL, reason ET_REPEAT with {tags, dates, more}) reads in the
 * worker's language and tells the health form to show its box.
 */

import { describe, expect, it } from "vitest";

import { formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";
import te from "@/lib/i18n/te";

import { ET_REPEAT_PATTERN, isEtRepeatRefusal, mapServerError } from "./server-error-phrases";

const en = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const teT = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

const DETAIL =
  "Already had an ET dose within 14 days of this date: B9-01 on 2026-05-10. "
  + "Record it again with et_repeat_acknowledged only if the vet ordered another dose";

describe("the ET-repeat refusal (health-fu-03)", () => {
  it("names one animal and its date", () => {
    const context = { reason: "ET_REPEAT", params: { tags: ["B9-01"], dates: ["2026-05-10"], more: 0 } };
    expect(mapServerError(en, DETAIL, 409, "LIFECYCLE_CONFLICT", context)).toBe(
      `Not saved: B9-01 had an ET dose on ${formatDate("2026-05-10")}. Tick a box below: the vet ordered another, or it was already given.`,
    );
    expect(mapServerError(teT, DETAIL, 409, "LIFECYCLE_CONFLICT", context)).toBe(
      fill(te["serverErrors.etRepeat"] ?? "", { tag: "B9-01", date: formatDate("2026-05-10") }),
    );
  });

  it("joins the animals dosed the same day, and lists each date when they differ", () => {
    expect(
      mapServerError(en, DETAIL, 409, "LIFECYCLE_CONFLICT", {
        reason: "ET_REPEAT",
        params: { tags: ["B9-01", "B9-02"], dates: ["2026-05-10", "2026-05-10"], more: 0 },
      }),
    ).toBe(
      `Not saved: B9-01, B9-02 had an ET dose on ${formatDate("2026-05-10")}. Tick a box below: the vet ordered another, or it was already given.`,
    );
    expect(
      mapServerError(en, DETAIL, 409, "LIFECYCLE_CONFLICT", {
        reason: "ET_REPEAT",
        params: { tags: ["B9-01", "B9-02"], dates: ["2026-05-10", "2026-05-12"], more: 3 },
      }),
    ).toBe(
      "Not saved: these animals had an ET dose within 14 days of this date: "
        + `B9-01 (${formatDate("2026-05-10")}), B9-02 (${formatDate("2026-05-12")}), …. `
        + "Tick a box below: the vet ordered another, or it was already given.",
    );
  });

  it("falls back to the pinned detail when the reason is missing or cannot be filled", () => {
    expect(ET_REPEAT_PATTERN.test(DETAIL)).toBe(true);
    expect(mapServerError(en, DETAIL, 409)).toBe(
      en("serverErrors.etRepeatMany", { animals: "B9-01 on 2026-05-10" }),
    );
    expect(
      mapServerError(en, DETAIL, 409, "LIFECYCLE_CONFLICT", {
        reason: "ET_REPEAT",
        params: { tags: ["B9-01"], dates: ["soon"] },
      }),
    ).toBe(en("serverErrors.etRepeatMany", { animals: "B9-01 on 2026-05-10" }));
  });

  it("tells the form to show its box", () => {
    expect(isEtRepeatRefusal(DETAIL, 409)).toBe(true);
    expect(isEtRepeatRefusal("anything", 409, { reason: "ET_REPEAT" })).toBe(true);
    expect(isEtRepeatRefusal(DETAIL, 422)).toBe(false);
    expect(isEtRepeatRefusal("Task is not pending", 409, { reason: "WITHDRAWAL" })).toBe(false);
  });
});
