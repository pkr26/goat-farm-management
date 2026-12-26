/**
 * health-08-worm-checks independent verification (round 1): the worm-check
 * guide and the drench-vaccine marks' wording.
 *
 * Written by the cluster's independent tester from the register (Q8,
 * CAL-DEWORMING, H08-GAP, LITTER-CHECKS):
 * - the guide is shown for each of the three herd rounds worked as worm
 *   checks (the June, August and October checks, the 1 February pre-kidding
 *   check and the kid-pen count) and for no other duty;
 * - it gives every pen of the farm, except quarantine, exactly one egg limit
 *   (200 for the late-pregnant, kidding and nursing pens; 400 for the kid
 *   pens, FOUNDATION and BREEDING; 500 for PREGNANCY_EARLY and RESTING) and
 *   spares the healthy adult does only in FOUNDATION, BREEDING,
 *   PREGNANCY_EARLY and RESTING, in English and Telugu;
 * - a mark names an HS or CCPP vaccine by its label, and a drench with no
 *   product without an empty "()".
 * The Telugu strings await the owner's native-speaker review.
 */

import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { AnimalOutCurrentBucket, type DrenchVaccineGapOut } from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import { interpolate, LANGUAGE_STORAGE_KEY, LanguageProvider, type TFn } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";

import {
  WORM_CHECK_PEN_EPG_LIMITS,
  WORM_CHECK_REFUGIA_PENS,
  WORM_CHECK_ROUND_KEYS,
  WormCheckGuide,
  drenchGapAnimalText,
  drenchGapRowText,
} from "./worm-check-guide";

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

const tEn: TFn = (key, vars) => interpolate(en[key], vars);
const tTe: TFn = (key, vars) => interpolate(te[key] ?? en[key], vars);

function renderGuide(roundKey: string | null | undefined, language: "en" | "te" = "en") {
  if (language === "te") window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  return render(
    <LanguageProvider>
      <WormCheckGuide roundKey={roundKey} />
    </LanguageProvider>,
  );
}

describe("which duties show the worm-check guide (health-08-worm-checks)", () => {
  it.each(["deworming_round", "prekidding_worm_check", "kid_pen_worm_count"])(
    "shows it for the %s round",
    async (key) => {
      renderGuide(key);
      expect(await screen.findByTestId("worm-check-guide")).toBeInTheDocument();
      expect(screen.getByText(en["health.wormCheck.title"])).toBeInTheDocument();
    },
  );

  it.each([
    "fmd_vaccination_round",
    "famacha_round",
    "famacha_wet_season_round",
    "ectoparasite_check_round",
    "young_stock_first_dose_round",
    "quarantine_deworm",
    "",
    null,
    undefined,
  ])("shows nothing for %s", (key) => {
    const { container } = renderGuide(key);
    expect(screen.queryByTestId("worm-check-guide")).not.toBeInTheDocument();
    expect(container.textContent).not.toContain(en["health.wormCheck.title"]);
  });

  it("knows exactly the three worm-check round keys", () => {
    expect([...WORM_CHECK_ROUND_KEYS].sort()).toEqual(
      ["deworming_round", "kid_pen_worm_count", "prekidding_worm_check"],
    );
  });
});

describe("the pen limits the guide states (register CAL-DEWORMING)", () => {
  it("gives every pen but quarantine one limit, the register's", () => {
    const pens = Object.values(AnimalOutCurrentBucket).filter((pen) => pen !== "QUARANTINE");
    expect(Object.keys(WORM_CHECK_PEN_EPG_LIMITS).sort()).toEqual([...pens].sort());
    expect(WORM_CHECK_PEN_EPG_LIMITS).toEqual({
      PREGNANCY_LATE: 200,
      DELIVERY: 200,
      RECOVERY: 200,
      MALE_KIDS: 400,
      FEMALE_KIDS: 400,
      FOUNDATION: 400,
      BREEDING: 400,
      PREGNANCY_EARLY: 500,
      RESTING: 500,
    });
    expect([...WORM_CHECK_REFUGIA_PENS].sort()).toEqual(
      ["BREEDING", "FOUNDATION", "PREGNANCY_EARLY", "RESTING"],
    );
  });

  it("lists each pen once, at its limit, in English", async () => {
    renderGuide("kid_pen_worm_count");
    const limits = await screen.findByTestId("worm-check-guide-limits");
    const label = (code: string) => enumLabel("bucket", code, "en");
    expect(limits).toHaveTextContent(
      `Pen limits, eggs per gram: 200 for ${label("PREGNANCY_LATE")}, ${label("DELIVERY")}, `
        + `${label("RECOVERY")}; 400 for ${label("MALE_KIDS")}, ${label("FEMALE_KIDS")}, `
        + `${label("FOUNDATION")}, ${label("BREEDING")}; 500 for ${label("PREGNANCY_EARLY")}, `
        + `${label("RESTING")}.`,
    );
    const text = limits.textContent ?? "";
    const limitPart = text.slice(0, text.indexOf("A pen at or over"));
    for (const pen of Object.keys(WORM_CHECK_PEN_EPG_LIMITS)) {
      expect(limitPart.split(label(pen)).length - 1, pen).toBe(1);
    }
    // The spared does are named only for the four refugia pens.
    const spared = text.slice(text.indexOf("except, in"));
    for (const pen of ["PREGNANCY_LATE", "DELIVERY", "RECOVERY", "MALE_KIDS", "FEMALE_KIDS"]) {
      expect(spared, pen).not.toContain(label(pen));
    }
    expect(spared).toContain("healthy adult does (18 months or older, eyelid score 1-2, body score 3 or more)");
  });

  it("states the limits with the pens' Telugu labels on a Telugu screen", async () => {
    renderGuide("prekidding_worm_check", "te");
    expect(await screen.findByText(te["health.wormCheck.title"] ?? "")).toBeInTheDocument();
    const label = (code: string) => enumLabel("bucket", code, "te");
    const limits = screen.getByTestId("worm-check-guide-limits");
    expect(limits.textContent).toBe(
      interpolate(te["health.wormCheck.limits"] ?? "", {
        pens200: [label("PREGNANCY_LATE"), label("DELIVERY"), label("RECOVERY")].join(", "),
        pens400: [label("MALE_KIDS"), label("FEMALE_KIDS"), label("FOUNDATION"), label("BREEDING")].join(", "),
        pens500: [label("PREGNANCY_EARLY"), label("RESTING")].join(", "),
        sparedPens: [label("FOUNDATION"), label("BREEDING"), label("PREGNANCY_EARLY"), label("RESTING")].join(", "),
      }),
    );
    expect(limits.textContent).not.toMatch(/\{\w+\}/);
    for (const id of ["sample", "scores", "drugs", "close"] as const) {
      const key = `health.wormCheck.${id}` as const;
      expect(screen.getByTestId(`worm-check-guide-${id}`)).toHaveTextContent(te[key] ?? "");
    }
  });
});

describe("the drench-vaccine marks' wording (register H08-GAP)", () => {
  const day = "2027-03-08";

  it("names an HS or CCPP vaccine by its label, in English and Telugu", () => {
    const hs: DrenchVaccineGapOut = {
      animal_id: 1, animal_tag: "G-1", date: day, kind: "VACCINE", name: "Haemorrhagic Septicaemia (HS)",
    };
    expect(drenchGapRowText(hs, tEn, "en")).toBe(
      `${en["taskGen.programme.hs"]} vaccine on ${formatDate(day, "en")}: less than a week from this deworming`,
    );
    const ccpp: DrenchVaccineGapOut = { ...hs, name: "CCPP" };
    expect(drenchGapAnimalText(ccpp, tTe, "te")).toBe(
      interpolate(te["health.form.drenchGapAnimalVaccine"] ?? "", {
        programme: te["taskGen.programme.ccpp"] ?? "",
        date: formatDate(day, "te"),
      }),
    );
    expect(drenchGapAnimalText(ccpp, tTe, "te")).not.toContain("CCPP vaccine");
  });

  it("words a drench with no product without an empty product, in both languages", () => {
    const bare: DrenchVaccineGapOut = { animal_id: 2, animal_tag: "G-2", date: day, kind: "DRENCH", name: null };
    for (const [t, language] of [[tEn, "en"], [tTe, "te"]] as const) {
      const row = drenchGapRowText(bare, t, language);
      const note = drenchGapAnimalText(bare, t, language);
      expect(row).not.toContain("()");
      expect(note).not.toContain("()");
      expect(row).not.toMatch(/\{\w+\}/);
      expect(note).not.toMatch(/\{\w+\}/);
      expect(row).toContain(formatDate(day, language));
    }
    const named = drenchGapRowText({ ...bare, name: "Closantel" }, tTe, "te");
    expect(named).toBe(
      interpolate(te["health.review.drenchGapDrench"] ?? "", { date: formatDate(day, "te"), product: "Closantel" }),
    );
  });
});

// ---------------------------------------------------------------------------
// Verification round 2 (independent tester)
// ---------------------------------------------------------------------------
// The round-1 repair gave the young kid, the scouring kid, the nose rule, the
// Bakrid lot and (June to October) the goats the check does not list their own
// lines. Round 2 checks the guide as the crew reads it, line by line in
// order: no line before the young kid's own line gives a drug that would reach
// it, the only closantel is scoped away from it, and the June-October line,
// which sends the crew to the goats in purchase-batch quarantine, keeps the
// farm's quarantine rule (their arrival duty: "handle quarantine animals LAST
// (dedicated boots/tools)").
const DRUGS = {
  en: { closantel: "closantel", fenbendazole: "fenbendazole", levamisole: "levamisole" },
  te: { closantel: "క్లోసాంటెల్", fenbendazole: "ఫెన్‌బెండజోల్", levamisole: "లెవామిసోల్" },
} as const;
const YOUNG_KID = { en: "under 2 months", te: "2 నెలల లోపు" } as const;
const SCOPED = { en: "Goats 2 months and older:", te: "2 నెలలు నిండిన మేకలు:" } as const;

function guideLines(): { id: string; text: string }[] {
  const guide = screen.getByTestId("worm-check-guide");
  return [...guide.querySelectorAll<HTMLElement>("p[data-testid]")].map((line) => ({
    id: (line.dataset.testid ?? "").replace("worm-check-guide-", ""),
    text: (line.textContent ?? "").toLowerCase(),
  }));
}

describe("no catch-all reaches the kid under 2 months (round 2)", () => {
  for (const language of ["en", "te"] as const) {
    it.each(["deworming_round", "prekidding_worm_check", "kid_pen_worm_count"])(
      `%s: its own line comes before any drug, and closantel never reaches it (${language})`,
      async (key) => {
        renderGuide(key, language);
        await screen.findByTestId("worm-check-guide");
        const lines = guideLines();
        const drugs = DRUGS[language];
        const order = lines.map((line) => line.id);
        const youngKid = order.indexOf("young-kid");
        expect(youngKid, order.join()).toBeGreaterThan(-1);
        // No line before the young kid's own line names a drug.
        for (const line of lines.slice(0, youngKid)) {
          for (const drug of Object.values(drugs)) {
            expect(line.text, `${line.id} names ${drug}`).not.toContain(drug.toLowerCase());
          }
        }
        // The young kid's line: fenbendazole, then levamisole, never closantel.
        const own = lines[youngKid]!.text;
        expect(own).toContain(YOUNG_KID[language].toLowerCase());
        expect(own.indexOf(drugs.fenbendazole.toLowerCase())).toBeGreaterThan(-1);
        expect(own.indexOf(drugs.levamisole.toLowerCase())).toBeGreaterThan(own.indexOf(drugs.fenbendazole.toLowerCase()));
        expect(own).not.toContain(drugs.closantel.toLowerCase());
        // Closantel appears only on the drug line scoped to goats 2 months
        // and older, and on the Bakrid lot's line (the owner's word only).
        const naming = lines.filter((line) => line.text.includes(drugs.closantel.toLowerCase()));
        expect(naming.map((line) => line.id).sort()).toEqual(["bakrid", "drugs"]);
        const drugLine = lines.find((line) => line.id === "drugs")!.text;
        expect(drugLine.startsWith(SCOPED[language].toLowerCase()), drugLine).toBe(true);
        for (const line of naming) {
          expect(line.text, line.id).not.toContain(YOUNG_KID[language].toLowerCase());
        }
      },
    );
  }
});

describe("the June-October line keeps the quarantine rule (round 2)", () => {
  // The arrival duty's words: en "LAST (dedicated boots/tools)", te
  // "చివర్లో చేయండి (వాటికే వేరు బూట్లు/పనిముట్లు)".
  const RULE = {
    en: { quarantine: "quarantine", last: /\blast\b/i, boots: /boots|tools/ },
    te: { quarantine: "క్వారంటైన్", last: /చివర/, boots: /బూట్|పనిముట్/ },
  } as const;

  for (const language of ["en", "te"] as const) {
    it(`sends the crew to the batch's goats only last, with their own boots and tools (${language})`, async () => {
      renderGuide("deworming_round", language);
      const line = (await screen.findByTestId("worm-check-guide-wet-season")).textContent ?? "";
      expect(line).toContain(RULE[language].quarantine);
      expect(line).toMatch(RULE[language].last);
      expect(line).toMatch(RULE[language].boots);
    });
  }
});

// ---------------------------------------------------------------------------
// Verification round 3 (independent tester)
// ---------------------------------------------------------------------------
// How a worm check is recorded. A pen's record through the round writes a
// deworming for every goat its review lists: the review cannot leave a listed
// goat out (backend tests/test_health_08_worm_checks_independent.py::
// test_r3_a_pen_record_through_the_check_covers_every_goat_its_review_lists).
// Below the pen limit the eyelid rules pick a few goats, and at or over it the
// healthy adult does of four pens are spared, so the goats checked and not
// dewormed must be excluded BEFORE the pen is recorded. The closing line is
// the guide's only word on it: told to record first and exclude after, the
// crew records (or deworms) the whole pen, the blanket drench the register
// retired (Q8: only the goats and pens the rules pick are drenched).
const ORDER_WORDS = {
  en: {
    exclude: /\bexclud/i,
    record: /\brecord/i,
    cue: /\b(first|before)\b/i,
    beforeRecord: /before (you )?record/i,
    // The other safe wording: each deworming recorded on the goat itself
    // (the one-animal form counts for the open round), never on the pen.
    onTheGoat: /record[^.;]*\bon the goat\b/i,
  },
  te: {
    exclude: /తీసివే/,
    record: /నమోదు/,
    cue: /ముందుగా|మొదట|ముందే/,
    beforeRecord: /నమోదు[^.;]{0,24}ముందు/,
    onTheGoat: /మేక మీదే[^.;]*నమోదు|నమోదు[^.;]*మేక మీదే/,
  },
} as const;

function excludesBeforeRecording(line: string, language: "en" | "te"): boolean {
  const words = ORDER_WORDS[language];
  const excludeAt = line.search(words.exclude);
  const recordAt = line.search(words.record);
  if (excludeAt === -1 || recordAt === -1) return false;
  if (words.beforeRecord.test(line) || words.onTheGoat.test(line)) return true;
  return excludeAt < recordAt && words.cue.test(line.slice(0, recordAt));
}

describe("the closing line puts the exclusions before the pen's record (round 3)", () => {
  it("the order check itself: a line in the right order passes, the reverse does not", () => {
    expect(
      excludesBeforeRecording(
        "First exclude the goats you checked and will not deworm; then record the deworming of the rest.",
        "en",
      ),
    ).toBe(true);
    expect(
      excludesBeforeRecording("Record each deworming on the goat; then exclude the goats you did not deworm.", "en"),
    ).toBe(true);
    expect(excludesBeforeRecording("Record each deworming; exclude the goats you did not deworm.", "en")).toBe(false);
  });

  for (const language of ["en", "te"] as const) {
    it.each(["deworming_round", "prekidding_worm_check", "kid_pen_worm_count"])(
      `%s: tells the crew to exclude the goats it will not deworm before it records the pen (${language})`,
      async (key) => {
        renderGuide(key, language);
        const line = (await screen.findByTestId("worm-check-guide-close")).textContent ?? "";
        expect(excludesBeforeRecording(line, language), line).toBe(true);
      },
    );
  }
});

// ---------------------------------------------------------------------------
// Verification round 4 (independent tester)
// ---------------------------------------------------------------------------
// When the exclusions are made. On the check day every listed goat is scored
// and each pen gives one pooled dung sample for the lab; a goat at eyelid
// score 4-5 or with bottle jaw is dewormed at once (CAL-FAMACHA). Whether a
// pen is dewormed, all but its healthy adult does, is decided by its egg
// count, which comes back after the check day (kid pens by the 3rd, every pen
// by the 5th: CAL-DEWORMING). An exclusion cannot be taken back, and a check
// whose every listed goat is dewormed or excluded closes (backend
// tests/test_health_08_worm_checks_independent.py::test_r4_a_pens_egg_count_
// comes_back_after_the_check_day_and_an_exclusion_is_final). So the sentence
// that tells the crew to exclude "first" must also keep a pen's goats on the
// check until its egg count is back; told only to exclude first, the crew
// excludes on the check day the goats the eyelid rules did not pick, the
// check closes, and a pen whose count then comes back at or over its limit is
// never dewormed.
const EGG_COUNT: Record<"en" | "te", RegExp> = {
  en: /\begg counts?\b|\blab\b|\bresults?\b|\bcounts? (?:is|are) back\b/i,
  te: /గుడ్ల లెక్క|ల్యాబ్|ఫలిత|రిపోర్ట్|నివేదిక/,
};
const EXCLUDE: Record<"en" | "te", RegExp> = { en: /\bexclud/i, te: /తీసివే/ };

/** The sentence that orders the exclusions, with the one before it. */
function exclusionSentence(line: string, language: "en" | "te"): string {
  const sentences = line.split(/(?<=[.!?])\s+/);
  const at = sentences.findIndex((sentence) => EXCLUDE[language].test(sentence));
  return at === -1 ? "" : sentences.slice(Math.max(at - 1, 0), at + 1).join(" ");
}

describe("the closing line keeps a pen's goats on the check until its egg count is back (round 4)", () => {
  it("the check itself: a line that waits for the count passes, today's order alone does not", () => {
    expect(
      EGG_COUNT.en.test(
        exclusionSentence(
          "When a pen's egg count is back from the lab, first exclude each listed goat you will not deworm.",
          "en",
        ),
      ),
    ).toBe(true);
    expect(
      EGG_COUNT.en.test(exclusionSentence("First exclude each listed goat you will not deworm. Then record.", "en")),
    ).toBe(false);
  });

  for (const language of ["en", "te"] as const) {
    it.each(["deworming_round", "prekidding_worm_check", "kid_pen_worm_count"])(
      `%s: the exclusions wait for the pen's egg count (${language})`,
      async (key) => {
        renderGuide(key, language);
        const line = (await screen.findByTestId("worm-check-guide-close")).textContent ?? "";
        const sentence = exclusionSentence(line, language);
        expect(sentence, line).not.toBe("");
        expect(sentence).toMatch(EGG_COUNT[language]);
      },
    );
  }
});
