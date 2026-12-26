/**
 * health-08-worm-checks, verification round 1 repair: the duty titles the
 * duty board and the worker tablet render from a duty's title key.
 *
 * - Every FAMACHA title keeps the register's nose rule (a runny nose with fever
 *   is possible PPR: isolate the goat and tell the owner), and the does' pens'
 *   title adds 'no levamisole near kidding' (CAL-FAMACHA).
 * - The June, August and October worm check scores every goat from 1 month,
 *   its list (and a pen drench) staying at 2 months (Q8, CAL-FAMACHA).
 * - The external-parasite check keeps the pyrethroid label's cautions: a dry,
 *   mild morning between 9 and 11, never a sick or thirsty goat
 *   (CAL-ECTOPARASITE). Its old Telugu 'పొడిగా చల్లగా' could read as a cold
 *   morning.
 * The Telugu strings await the owner's native-speaker review.
 */

import { describe, expect, it } from "vitest";

import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { resolveTaskTitle } from "@/lib/task-title";

const NOSE_EN = "runny nose + fever: isolate, report";
const NOSE_TE = "ముక్కు కారుతూ జ్వరం ఉంటే: ఆ మేకను వెంటనే విడదీసి, యజమానికి చెప్పండి";

describe("the FAMACHA duty titles (CAL-FAMACHA)", () => {
  it.each(["famacha_round", "famacha_wet_season_round", "famacha_doe_pens_round"])(
    "%s ends with the nose rule in English and Telugu",
    (key) => {
      const duty = { title: "x", title_key: key, title_args: {} };
      const english = resolveTaskTitle(duty, "en");
      const telugu = resolveTaskTitle(duty, "te");
      expect(english).not.toBe("x");
      expect(telugu).not.toBe("x");
      expect(english.startsWith("FAMACHA and Five Point Check")).toBe(true);
      expect(english.endsWith(NOSE_EN)).toBe(true);
      expect(telugu.endsWith(NOSE_TE)).toBe(true);
      expect(english.length).toBeLessThanOrEqual(200);
    },
  );

  it("bans levamisole near kidding on the does' pens only", () => {
    const duty = (key: string) => ({ title: "x", title_key: key, title_args: {} });
    expect(resolveTaskTitle(duty("famacha_doe_pens_round"), "en")).toContain("no levamisole near kidding");
    expect(resolveTaskTitle(duty("famacha_doe_pens_round"), "te")).toContain(
      "ఈతకు దగ్గరలో ఉన్న తల్లులకు లెవామిసోల్ వద్దు",
    );
    expect(resolveTaskTitle(duty("famacha_round"), "en")).not.toContain("levamisole");
    expect(resolveTaskTitle(duty("famacha_wet_season_round"), "en")).not.toContain("levamisole");
  });
});

describe("the June, August and October worm check (Q8, CAL-FAMACHA)", () => {
  it("scores every goat from 1 month and lists goats from 2 months, in English and Telugu", () => {
    const duty = {
      title: "x",
      title_key: "deworming_round",
      title_args: { month: "August", year: 2027 },
    };
    const english = resolveTaskTitle(duty, "en");
    expect(english).toContain("Worm check (August 2027)");
    expect(english).toContain("every goat from 1 month (list: 2 months+)");
    expect(english).toContain("deworm only by the rules");
    const telugu = resolveTaskTitle(duty, "te");
    for (const phrase of [
      "1 నెల నిండిన ప్రతి మేకకు",
      "లిస్టులో 2 నెలలు నిండినవే",
      "నియమాలు ఎంచిన మేకలకు, దొడ్లకు మాత్రమే నులిపురుగుల మందు",
    ]) {
      expect(telugu, phrase).toContain(phrase);
    }
    expect(telugu).not.toContain("{");
  });
});

describe("the external-parasite check (CAL-ECTOPARASITE)", () => {
  it("keeps the label's cautions in English and a mild, not cold, morning in Telugu", () => {
    const english = en["taskGen.ectoparasite_check_round"];
    for (const clause of ["dry mild 9-11 am", "not sick/thirsty", "late-pregnant does: spot only"]) {
      expect(english, clause).toContain(clause);
    }
    const telugu = te["taskGen.ectoparasite_check_round"] ?? "";
    expect(telugu).toContain("ఎండ, చలి ఎక్కువ లేని పొడి ఉదయం 9-11 గంటల మధ్య");
    expect(telugu).toContain("జబ్బుగా ఉన్న, దాహంతో ఉన్న మేకలకు ఈ మందు వద్దు");
    expect(telugu).toContain("గోమార్లు, పేలు, గజ్జి");
    expect(telugu).not.toContain("చల్లగా");
  });
});
