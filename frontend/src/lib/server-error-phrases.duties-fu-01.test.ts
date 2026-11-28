/**
 * duties-fu-01: a bare Done on the monthly weighing round is refused with a
 * 409 (backend api/tasks.py WEIGHING_NEEDS_WEIGHTS_DETAIL) until a weight is
 * recorded for it. The refusal must reach the crew as an instruction in
 * their language, not the generic "refresh and try again" lifecycle sentence,
 * which would send a worker who has just weighed the pen tapping Done again.
 */

import { describe, expect, it } from "vitest";

import { translate, type MessageKey } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";

// Byte-exact backend detail (backend/tests/test_weighing_round_guard.py pins
// the same bytes in this module's source).
const DETAIL =
  "Record the weights first (animal page › Record weight), or skip this round with a reason";

const EN_PHRASE =
  "Record the weights first: open each animal and use Record weight. If the round cannot be done, skip it with a reason.";
const TE_PHRASE =
  'ముందు బరువులు నమోదు చేయండి: ప్రతి మేక పేజీ తెరిచి "బరువు నమోదు చేయండి" వాడండి. రౌండ్ చేయలేకపోతే, కారణం రాసి వదిలేయండి.';

function inLanguage(language: "en" | "te") {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

describe("weighing-round refusal (duties-fu-01)", () => {
  it("maps the backend detail to its own catalog key, ahead of the lifecycle family code", () => {
    expect(mapServerError((k) => k, DETAIL, 409, "LIFECYCLE_CONFLICT")).toBe(
      "serverErrors.weighingNeedsWeights",
    );
    // Code-less responses (proxies, older deploys) map the same way.
    expect(mapServerError((k) => k, DETAIL, 409)).toBe("serverErrors.weighingNeedsWeights");
    expect(mapServerError((k) => k, DETAIL)).toBe("serverErrors.weighingNeedsWeights");
  });

  it("renders the English and Telugu instructions", () => {
    expect(mapServerError(inLanguage("en"), DETAIL, 409, "LIFECYCLE_CONFLICT")).toBe(EN_PHRASE);
    expect(mapServerError(inLanguage("te"), DETAIL, 409, "LIFECYCLE_CONFLICT")).toBe(TE_PHRASE);
  });

  it("names the animal page's real Record weight button in both languages", () => {
    expect(EN_PHRASE).toContain(translate("en", "animalDetail.actions.recordWeight"));
    expect(TE_PHRASE).toContain(`"${translate("te", "animalDetail.actions.recordWeight")}"`);
  });

  it("does not match a near-miss wording", () => {
    // A changed backend sentence must fail loudly here, not map silently.
    expect(
      mapServerError((k) => k, "Record the weights first, or skip this round with a reason", 409),
    ).toBe("Record the weights first, or skip this round with a reason");
  });
});
