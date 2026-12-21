/**
 * health-08-worm-checks, verification round 1 repair: the worm-check guide.
 *
 * The register's rules for a sub-group of goats reach that group before any
 * catch-all (CAL-FAMACHA, CAL-DEWORMING, LITTER-CHECKS, CAL-BAKRID):
 * - a kid under 2 months is dewormed only at eyelid 4-5 or with bottle jaw, on
 *   its own, with fenbendazole then levamisole by its own weighed weight, and
 *   recorded on the kid; the drug pairs and the eyelid rules are scoped to
 *   goats 2 months and older;
 * - a scouring kid from 3 weeks gets the coccidiosis medicine and oral fluids
 *   the same day;
 * - a runny nose with fever is possible PPR: isolate the goat, tell the owner;
 * - the Bakrid lot's males get no routine scoring from 4 weeks before Bakrid
 *   until a week after it, the owner excluding them with a reason, and an ill
 *   one gets the short-withdrawal pair (never a single 'shortest' medicine);
 * - from June to October (WET_SEASON_WORM_CHECK_KEYS) the check is also that
 *   fortnight's FAMACHA scoring of every goat from 1 month, the kids under
 *   2 months and the goats in purchase-batch quarantine it does not list too;
 *   round 2: the quarantine pen is scored last, after all the other pens,
 *   with its own boots and tools (the batch's arrival-duty rule), and a batch
 *   goat is never dewormed from the round.
 * The Telugu strings await the owner's native-speaker review.
 */

import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { interpolate, LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import en, { type MessageKey } from "@/lib/i18n/en";
import te from "@/lib/i18n/te";

import { WET_SEASON_WORM_CHECK_KEYS, WORM_CHECK_ROUND_KEYS, WormCheckGuide } from "./worm-check-guide";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

function renderGuide(roundKey: string, language: "en" | "te" = "en") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  return render(
    <LanguageProvider>
      <WormCheckGuide roundKey={roundKey} />
    </LanguageProvider>,
  );
}

/** The guide's paragraphs, by their test-id suffix, in DOM order. */
async function guideLines(): Promise<string[]> {
  const guide = await screen.findByTestId("worm-check-guide");
  return [...guide.querySelectorAll("[data-testid^='worm-check-guide-']")].map((node) =>
    (node.getAttribute("data-testid") ?? "").replace("worm-check-guide-", ""),
  );
}

function text(id: string): string {
  return screen.getByTestId(`worm-check-guide-${id}`).textContent ?? "";
}

const LINES = ["limits", "scores", "young-kid", "scours", "drugs", "nose", "bakrid", "close"];
const KEY_OF: Record<string, MessageKey> = {
  sample: "health.wormCheck.sample",
  "wet-season": "health.wormCheck.wetSeason",
  scores: "health.wormCheck.scores",
  "young-kid": "health.wormCheck.youngKid",
  scours: "health.wormCheck.scours",
  drugs: "health.wormCheck.drugs",
  nose: "health.wormCheck.nose",
  bakrid: "health.wormCheck.bakridLot",
  close: "health.wormCheck.close",
};
// The pen limits keep their words (the repair adds lines). Round 3 reorders
// the close line: the goats checked and not dewormed are excluded first,
// because a pen's record writes a deworming for every goat its review lists.
// Round 4: a goat dewormed at once on the check day is recorded on the goat
// itself, and a pen's goats are excluded only once its egg count is back from
// the lab (an exclusion is final and the check closes once nothing is left,
// while the count decides the pen's drench).
const LIMITS_EN =
  "Pen limits, eggs per gram: 200 for {pens200}; 400 for {pens400}; 500 for {pens500}. A pen at or over "
  + "its limit: deworm every goat of that pen on this round's list (2 months and older; a younger kid only at "
  + "eyelid score 4-5 or with bottle jaw), except, in {sparedPens}, healthy adult does (18 months or older, "
  + "eyelid score 1-2, body score 3 or more).";
const CLOSE_EN =
  "On the check day, deworm at once each listed goat the eyelid rules pick and record it on the goat itself "
  + "(set Linked duty to none, then pick Single animal): it counts for this check. Wait for each pen's egg count "
  + "from the lab before you exclude any of its goats: an exclusion cannot be undone, and the check closes "
  + "once every listed goat is dewormed or excluded. When a pen's count is back, first exclude each of its "
  + "listed goats you checked and will not deworm (under the limit, the goats the eyelid rules did not pick; "
  + "at or over it, the healthy adult does the pen limits spare): in the Herd round progress panel above, "
  + "tick it, type the reason 'Checked — no drench needed' and press 'Exclude selected targets'. Only then "
  + "review each pen and record the deworming of the goats it still lists: a pen's record marks every goat its "
  + "review lists as dewormed. 14 days after deworming a pen, send a second sample from the same 10 goats: it "
  + "shows whether the dewormer worked. Keep at least a week between a deworming and a PPR, Goat Pox, FMD, HS "
  + "or CCPP vaccine.";

describe("every worm check's guide reaches each group of goats with its own rule (en)", () => {
  it.each(["deworming_round", "prekidding_worm_check", "kid_pen_worm_count"])(
    "orders the lines so no catch-all comes before a group's own line (%s)",
    async (key) => {
      renderGuide(key);
      const wet = WET_SEASON_WORM_CHECK_KEYS.has(key) ? ["wet-season"] : [];
      expect(await guideLines()).toEqual(["sample", ...wet, ...LINES]);

      const youngKid = text("young-kid");
      for (const phrase of [
        "A kid under 2 months",
        "eyelid score 4 or 5 or with bottle jaw",
        "never for thinness or a score of 3",
        "on its own, never with its pen",
        "not on this round",
        "fenbendazole, then levamisole",
        "own weighed weight",
      ]) {
        expect(youngKid, phrase).toContain(phrase);
      }

      const scours = text("scours");
      for (const phrase of [
        "3 weeks to 6 months",
        "watery or bloody scours",
        "coccidiosis medicine",
        "oral fluids",
        "tell the owner",
      ]) {
        expect(scours, phrase).toContain(phrase);
      }

      const drugs = text("drugs");
      const scope = "Goats 2 months and older:";
      expect(drugs.startsWith(scope)).toBe(true);
      expect(drugs.indexOf("closantel")).toBeGreaterThan(scope.length);
      expect(drugs).toContain("No albendazole for females 6 months or older");
      expect(drugs).toContain("no levamisole for late-pregnant or kidding does");
      expect(text("scores")).toContain("deworm only the goats 2 months and older that the eyelid rules pick");

      const nose = text("nose");
      for (const phrase of ["temperature", "PPR", "isolate", "tell the owner at once", "the same day"]) {
        expect(nose, phrase).toContain(phrase);
      }

      const bakrid = text("bakrid");
      for (const phrase of [
        "from 4 weeks before Bakrid until a week after it",
        "no routine scoring",
        "no deworming with their pen",
        "the owner excludes them",
        "Bakrid lot: no routine check",
        "fenbendazole, then levamisole",
        "closantel only if the owner says so",
        "withdrawal ends",
      ]) {
        expect(bakrid, phrase).toContain(phrase);
      }
      expect(bakrid).not.toContain("shortest");

      expect(en["health.wormCheck.limits"]).toBe(LIMITS_EN);
      expect(en["health.wormCheck.close"]).toBe(CLOSE_EN);
      expect(text("close")).toBe(CLOSE_EN);
      expect(text("limits")).toContain(
        "deworm every goat of that pen on this round's list (2 months and older; "
          + "a younger kid only at eyelid score 4-5 or with bottle jaw)",
      );
    },
  );
});

describe("the same rules on a Telugu screen", () => {
  it.each(["deworming_round", "prekidding_worm_check", "kid_pen_worm_count"])(
    "shows each line's Telugu (%s)",
    async (key) => {
      renderGuide(key, "te");
      const wet = WET_SEASON_WORM_CHECK_KEYS.has(key) ? ["wet-season"] : [];
      expect(await guideLines()).toEqual(["sample", ...wet, ...LINES]);
      for (const id of ["sample", ...wet, ...LINES.filter((line) => line !== "limits")]) {
        const catalogKey = KEY_OF[id]!;
        expect(TE[catalogKey], catalogKey).toBeTruthy();
        expect(text(id), id).toBe(TE[catalogKey]);
      }
      const label = (code: string) => enumLabel("bucket", code, "te");
      expect(text("limits")).toBe(
        interpolate(TE["health.wormCheck.limits"] ?? "", {
          pens200: [label("PREGNANCY_LATE"), label("DELIVERY"), label("RECOVERY")].join(", "),
          pens400: [label("MALE_KIDS"), label("FEMALE_KIDS"), label("FOUNDATION"), label("BREEDING")].join(", "),
          pens500: [label("PREGNANCY_EARLY"), label("RESTING")].join(", "),
          sparedPens: [label("FOUNDATION"), label("BREEDING"), label("PREGNANCY_EARLY"), label("RESTING")].join(", "),
        }),
      );

      const youngKid = text("young-kid");
      for (const phrase of ["ఒక్కదానికే", "లెవామిసోల్", "సొంత బరువు"]) expect(youngKid, phrase).toContain(phrase);
      expect(text("scours")).toContain("కాక్సిడియోసిస్ మందు");
      expect(text("scours")).toContain("ORS");
      expect(text("drugs").startsWith("2 నెలలు నిండిన మేకలు:")).toBe(true);
      expect(text("nose")).toContain("PPR");
      expect(text("nose")).toContain("విడదీసి");
      const bakrid = text("bakrid");
      for (const phrase of [
        "తర్వాత ఒక వారం వరకు",
        "ఫెన్‌బెండజోల్, తర్వాత లెవామిసోల్",
        "యజమాని చెబితేనే క్లోసాంటెల్",
        "బక్రీద్ అమ్మకం: మామూలు పరీక్ష వద్దు",
      ]) {
        expect(bakrid, phrase).toContain(phrase);
      }
      expect(bakrid).not.toContain("అన్నిటికంటే తక్కువ");

      const guide = screen.getByTestId("worm-check-guide");
      expect(guide.textContent).not.toMatch(/\{\w+\}/);
    },
  );
});

describe("the June-October line (WET_SEASON_WORM_CHECK_KEYS)", () => {
  it("is the check of every pen only, a subset of the worm-check keys", () => {
    expect([...WET_SEASON_WORM_CHECK_KEYS]).toEqual(["deworming_round"]);
    for (const key of WET_SEASON_WORM_CHECK_KEYS) expect(WORM_CHECK_ROUND_KEYS.has(key), key).toBe(true);
  });

  it("tells the crew to score the goats the check does not list, in English and Telugu", async () => {
    const view = renderGuide("deworming_round");
    const english = (await screen.findByTestId("worm-check-guide-wet-season")).textContent ?? "";
    for (const phrase of [
      "June to October",
      "from 1 month",
      "not on the list",
      "goats in purchase-batch quarantine",
      "young-kid rule",
      "tell the owner at once",
      // Round 2: the arrival duty's rule ("handle quarantine animals LAST
      // (dedicated boots/tools)") wherever the line sends the crew there.
      "Score the quarantine pen last, after all the other pens",
      "that pen's own boots and tools",
      "wash your hands with soap",
      "do not deworm it from this round",
    ]) {
      expect(english, phrase).toContain(phrase);
    }
    expect(english).not.toContain("with the rest");
    view.unmount();
    window.localStorage.clear();
    renderGuide("deworming_round", "te");
    const telugu = (await screen.findByTestId("worm-check-guide-wet-season")).textContent ?? "";
    for (const phrase of [
      "1 నెల నిండిన",
      "లిస్టులో లేని",
      "క్వారంటైన్‌లో ఉన్న మేకకు",
      "క్వారంటైన్ దొడ్డిలో ఉన్న మేకలకు మిగతా దొడ్లు అన్నీ అయ్యాక చివర్లో",
      "ఆ దొడ్డి కోసమే ఉంచిన వేరు బూట్లు, పనిముట్లతో",
      "సబ్బుతో చేతులు కడుక్కోండి",
    ]) {
      expect(telugu, phrase).toContain(phrase);
    }
    expect(telugu).not.toContain("మిగతా మేకలతో పాటే");
  });

  it.each(["prekidding_worm_check", "kid_pen_worm_count"])("is not on the %s guide", async (key) => {
    renderGuide(key);
    await screen.findByTestId("worm-check-guide");
    expect(screen.queryByTestId("worm-check-guide-wet-season")).not.toBeInTheDocument();
  });
});
