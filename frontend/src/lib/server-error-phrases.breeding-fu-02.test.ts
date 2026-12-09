/**
 * breeding-fu-02: the breeding-01 quarantine refusals in the worker's
 * language.
 *
 * - A dam that kidded in her purchase quarantine waits for her batch's
 *   release: completing or skipping her weaning duty, or recording a new
 *   pregnancy for her, is refused with the reason AWAITS_QUARANTINE_RELEASE
 *   (backend schemas/common.py). The weaning and skip details are pinned
 *   byte-exact too, for a path that drops the reason.
 * - A doe in the quarantine pen with no batch release pending must leave
 *   quarantine before a pregnancy or a kidding is recorded for her
 *   (services/breeding.py record_unrecorded_service_pregnancy, services/
 *   kidding.py record_kidding); the tag is interpolated, so the shape is
 *   pinned.
 *
 * Each used to read as the lifecycle family's "refresh and try again" (the
 * tablet: "Not saved — tell the manager").
 */

import { describe, expect, it } from "vitest";

import { translate, type MessageKey } from "@/lib/i18n";
import { mapServerError, mapWorkerServerError } from "@/lib/server-error-phrases";

function inLanguage(language: "en" | "te") {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

const WEANING_DETAIL =
  "The dam is waiting for her batch's quarantine release; complete the release first";
const SKIP_DETAIL =
  "This duty moves the dam and her kids on after their quarantine release; complete it once they are released";
const KIDDED_DETAIL =
  "Q-7 kidded during her quarantine — record a new pregnancy after her batch's quarantine release";
const PREGNANCY_NO_RELEASE =
  "Q-7 is in quarantine with no purchase-batch release pending — move her out of quarantine first, then record the pregnancy";
const KIDDING_NO_RELEASE =
  "Q-7 is in quarantine with no purchase-batch release pending — move her out of quarantine before recording the kidding";

const AWAITS_EN =
  "This doe is waiting for her batch's quarantine release; complete the release first.";
const AWAITS_TE =
  "ఈ మేక తన బ్యాచ్ క్వారంటైన్ విడుదల కోసం వేచి ఉంది; ముందు విడుదల పని పూర్తి చేయండి.";

describe("quarantine refusals (breeding-fu-02)", () => {
  it.each([WEANING_DETAIL, SKIP_DETAIL, KIDDED_DETAIL])(
    "names the release for the reason AWAITS_QUARANTINE_RELEASE: %s",
    (detail) => {
      const context = { reason: "AWAITS_QUARANTINE_RELEASE" };
      expect(mapServerError(inLanguage("en"), detail, 409, "LIFECYCLE_CONFLICT", context)).toBe(
        AWAITS_EN,
      );
      expect(mapServerError(inLanguage("te"), detail, 409, "LIFECYCLE_CONFLICT", context)).toBe(
        AWAITS_TE,
      );
      // The tablet never falls back to "tell the manager" for it.
      expect(
        mapWorkerServerError(inLanguage("te"), detail, 409, "LIFECYCLE_CONFLICT", context),
      ).toBe(AWAITS_TE);
    },
  );

  it.each([WEANING_DETAIL, SKIP_DETAIL])(
    "maps the weaning and skip details without the reason: %s",
    (detail) => {
      expect(mapServerError(inLanguage("en"), detail, 409, "LIFECYCLE_CONFLICT")).toBe(AWAITS_EN);
      expect(mapServerError(inLanguage("te"), detail, 409, "LIFECYCLE_CONFLICT")).toBe(AWAITS_TE);
    },
  );

  it.each([PREGNANCY_NO_RELEASE, KIDDING_NO_RELEASE])(
    "names the doe that must leave a quarantine with no release coming: %s",
    (detail) => {
      expect(mapServerError(inLanguage("en"), detail, 409, "LIFECYCLE_CONFLICT")).toBe(
        translate("en", "serverErrors.quarantineNoRelease", { tag: "Q-7" }),
      );
      const te = mapServerError(inLanguage("te"), detail, 409, "LIFECYCLE_CONFLICT");
      expect(te).toBe(translate("te", "serverErrors.quarantineNoRelease", { tag: "Q-7" }));
      expect(te).toContain("Q-7");
      expect(te).not.toMatch(/quarantine|release/i);
      expect(
        mapWorkerServerError(inLanguage("te"), detail, 409, "LIFECYCLE_CONFLICT"),
      ).toBe(te);
    },
  );

  it("leaves a near-miss detail to the family sentence", () => {
    const nearMiss = "Q-7 is in quarantine — move her out first";
    expect(mapServerError(inLanguage("en"), nearMiss, 409, "LIFECYCLE_CONFLICT")).toBe(
      translate("en", "serverErrors.lifecycleConflict"),
    );
  });
});
