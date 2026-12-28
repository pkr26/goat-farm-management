/**
 * frontend-01 independent verification (round 1): the generated duty titles a
 * worker acts on, rendered through resolveTaskTitle from the exact payloads
 * the backend sends (services/breeding.py, kidding.py, models/helpers.py).
 *
 * The backend never sends a `bucket` title arg today, so the five duties that
 * name a destination pen must still say the right pen, in words, in both
 * languages. The Telugu titles that already named the pen in words must not
 * change, and the husbandry nouns (udder, tail-head, bedding, feed bunks,
 * weigh sling, colostrum, placenta) must reach the card as the farm words.
 */

import { describe, expect, it } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { TE_PEN } from "@/lib/i18n/te-glossary";

import { resolveTaskTitle, type TaskTitleSource } from "./task-title";

const TAG = "NZB-014";
const KIDDING_DATE = "2026-12-20";

// The backend's own payloads: legacy English `title` (raw pen codes) plus the
// title_key / title_args the frontend renders from.
const DELIVERY_DUTY: TaskTitleSource = {
  title: `Move ${TAG} to DELIVERY (kidding in ~2 weeks)`,
  title_key: "move_to_delivery",
  title_args: { tag: TAG, kidding_date: KIDDING_DATE, due_date: "2026-12-05" },
};
const PREGNANCY_LATE_DUTY: TaskTitleSource = {
  title: `Move ${TAG} to PREGNANCY_LATE (gestation day 100 — ration step-up)`,
  title_key: "move_to_pregnancy_late",
  title_args: { tag: TAG, due_date: "2026-10-31" },
};
const WEAN_DUTY: TaskTitleSource = {
  title: `Wean kids of ${TAG}; doe → RESTING`,
  title_key: "wean_kids",
  title_args: { tag: TAG, due_date: "2027-02-18" },
};
const RESTING_DUTY: TaskTitleSource = {
  title: `Move ${TAG} to RESTING after postpartum recovery`,
  title_key: "move_to_resting",
  title_args: { tag: TAG, due_date: "2027-01-03" },
};
const RELEASE_DUTY: TaskTitleSource = {
  title: "Day 45: 10% zinc sulfate footbath → release to FOUNDATION",
  title_key: "quarantine_release",
  title_args: { batch_id: 7, day: 45, due_date: "2026-12-30" },
};

const RAW_PEN_CODE =
  /\b(QUARANTINE|FOUNDATION|BREEDING|PREGNANCY_EARLY|PREGNANCY_LATE|DELIVERY|RECOVERY|RESTING|MALE_KIDS|FEMALE_KIDS)\b/;

describe("destination-pen duties from real backend payloads (no bucket arg)", () => {
  it.each([
    [DELIVERY_DUTY, `Move ${TAG} to Delivery (kidding in ~2 weeks)`],
    [PREGNANCY_LATE_DUTY, `Move ${TAG} to Pregnancy B (gestation day 100 — ration step-up)`],
    [WEAN_DUTY, `Wean kids of ${TAG}; doe → Resting`],
    [RESTING_DUTY, `Move ${TAG} to Resting after postpartum recovery`],
    // frontend-04: the batch duty leads with its batch label.
    // animals-fu-01 (rider 5): one English pattern for the release keys.
    [RELEASE_DUTY, "[Batch #7] Day 45: 10% zinc sulfate footbath → release to the Foundation pen"],
  ])("renders %j in English with the pen's label", (duty, english) => {
    expect(resolveTaskTitle(duty, "en")).toBe(english);
  });

  it.each([
    [DELIVERY_DUTY, `${TAG} ను ప్రసూతి ${TE_PEN.to} మార్చండి (సుమారు 2 వారాల్లో ప్రసవం)`],
    // The titles now use the frontend-03 glossary pen word (TE_PEN.to), and
    // the renderer's default pen label fills {bucket} exactly. te-fu-01: the
    // day-100 step-up is more concentrate (దాణా), not more fodder (పశుగ్రాసం).
    [PREGNANCY_LATE_DUTY, `${TAG} ను గర్భం B ${TE_PEN.to} మార్చండి (గర్భం 100వ రోజు — దాణా పెంపు)`],
    [RESTING_DUTY, `ప్రసవానంతర కోలుకోవడం తర్వాత ${TAG} ను విశ్రాంతి ${TE_PEN.to} మార్చండి`],
    // animals-01-fu re-baseline: the release takes the pen word too
    // ('ఫౌండేషన్ కు' left the case ending loose after the pen's name).
    [RELEASE_DUTY, `[బ్యాచ్ #7] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఫౌండేషన్ ${TE_PEN.to} విడుదల`],
    // Weaning now says మాన్పించండి (not 'remove the milk') and the dam is the
    // kids' mother; the destination pen word is unchanged.
    [WEAN_DUTY, `${TAG} పిల్లలకు పాలు మాన్పించండి; తల్లి మేక → విశ్రాంతి`],
  ])("renders %j in Telugu with the pen's Telugu name", (duty, telugu) => {
    expect(resolveTaskTitle(duty, "te")).toBe(telugu);
  });

  it("names the same pen the backend moves the animal to", () => {
    // Completing each duty moves the animal (services/tasks.py complete_task);
    // the title must name that pen, never a different one.
    const destinations: [TaskTitleSource, string][] = [
      [DELIVERY_DUTY, "DELIVERY"],
      [PREGNANCY_LATE_DUTY, "PREGNANCY_LATE"],
      [WEAN_DUTY, "RESTING"],
      [RESTING_DUTY, "RESTING"],
      [RELEASE_DUTY, "FOUNDATION"],
    ];
    for (const [duty, code] of destinations) {
      // The legacy English title names the same code.
      expect(duty.title).toContain(code);
      for (const language of ["en", "te"] as const) {
        const rendered = resolveTaskTitle(duty, language);
        expect(rendered, `${duty.title_key} ${language}`).toContain(enumLabel("bucket", code, language));
        expect(rendered, `${duty.title_key} ${language}`).not.toMatch(RAW_PEN_CODE);
        expect(rendered, `${duty.title_key} ${language}`).not.toContain("{bucket}");
      }
    }
  });

  it("still renders the pen for older payloads with null or missing title_args", () => {
    for (const title_args of [null, undefined]) {
      expect(
        resolveTaskTitle({ title: RELEASE_DUTY.title, title_key: "quarantine_release", title_args }, "en"),
      ).toBe("Day 45: 10% zinc sulfate footbath → release to the Foundation pen");
      expect(
        resolveTaskTitle({ title: RELEASE_DUTY.title, title_key: "quarantine_release", title_args }, "te"),
      ).toBe(`రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఫౌండేషన్ ${TE_PEN.to} విడుదల`);
    }
  });

  it("does not double the pen word in Telugu for any pen a payload could name", () => {
    for (const key of ["move_to_delivery", "move_to_pregnancy_late", "move_to_resting"]) {
      for (const code of ["DELIVERY", "PREGNANCY_LATE", "RESTING", "RECOVERY", "MALE_KIDS"]) {
        const rendered = resolveTaskTitle(
          { title: "fallback", title_key: key, title_args: { tag: TAG, bucket: code } },
          "te",
        );
        expect(rendered, `${key} ${code}`).toContain(`${enumLabel("bucket", code, "te")} ${TE_PEN.to}`);
        // One pen word per title (frontend-03: the glossary's pen forms).
        const penWords = rendered
          .split(/\s+/)
          .filter((word) => Object.values(TE_PEN).some((form) => word.startsWith(form)));
        expect(penWords, `${key} ${code}`).toHaveLength(1);
      }
    }
  });
});

describe("bucket args the payload carries itself", () => {
  it("lets a payload's own pen win over the duty's default", () => {
    const duty = { ...DELIVERY_DUTY, title_args: { ...DELIVERY_DUTY.title_args, bucket: "RECOVERY" } };
    expect(resolveTaskTitle(duty, "en")).toBe(`Move ${TAG} to Recovery (kidding in ~2 weeks)`);
    expect(resolveTaskTitle(duty, "te")).toContain(`కోలుకునే దశ ${TE_PEN.to}`);
  });

  it("labels a lower-case or padded pen code instead of echoing it", () => {
    for (const bucket of ["male_kids", "  MALE_KIDS  ", "Male_Kids"]) {
      const duty = { ...RELEASE_DUTY, title_args: { ...RELEASE_DUTY.title_args, bucket } };
      // enumLabel's English bucket map is keyed by the upper-case wire code;
      // another casing humanizes ("Male Kids"), which is still words.
      expect(resolveTaskTitle(duty, "en"), bucket).toMatch(
        /^\[Batch #7\] Day 45: 10% zinc sulfate footbath → release to the Male kids pen$/i,
      );
      expect(resolveTaskTitle(duty, "en"), bucket).not.toMatch(/male_kids/i);
      expect(resolveTaskTitle(duty, "te"), bucket).toContain("మగ పిల్లలు");
      expect(resolveTaskTitle(duty, "te"), bucket).not.toMatch(/male_kids/i);
    }
  });

  it("humanizes a pen code this catalog does not know yet, never SCREAMING_SNAKE", () => {
    const duty = { ...RESTING_DUTY, title_args: { tag: TAG, bucket: "NURSERY_PEN" } };
    expect(resolveTaskTitle(duty, "en")).toBe(`Move ${TAG} to Nursery Pen after postpartum recovery`);
    expect(resolveTaskTitle(duty, "te")).not.toContain("NURSERY_PEN");
  });
});

describe("kidding duties: the husbandry nouns a worker checks", () => {
  it("asks for udder fill and the tail-head, not sorghum and peel", () => {
    const watch: TaskTitleSource = {
      title: `Kidding watch: ${TAG} (due ${KIDDING_DATE}) — check udder fill, tail-head ligaments, vulva discharge`,
      title_key: "kidding_watch",
      title_args: { tag: TAG, kidding_date: KIDDING_DATE, days_before: 3, due_date: "2026-12-17" },
    };
    const telugu = resolveTaskTitle(watch, "te");
    expect(telugu).toContain("పొదుగు నిండిందా");
    expect(telugu).toContain("తోక మొదలు");
    expect(telugu).toContain(TAG);
    expect(telugu).not.toContain("జొన్న");
    expect(telugu).not.toMatch(/తొక(?!్క)/);
    // The ISO kidding date renders as a localized date, not raw.
    expect(telugu).not.toContain(KIDDING_DATE);
    // English is unchanged apart from the date format.
    expect(resolveTaskTitle(watch, "en")).toMatch(
      new RegExp(`^Kidding watch: ${TAG} \\(due .+\\) — check udder fill, tail-head ligaments, vulva discharge$`),
    );
  });

  it("keeps the due-day labour watch variant (days_before 0) intact", () => {
    const due: TaskTitleSource = {
      title: "fallback",
      title_key: "kidding_watch",
      title_args: { tag: TAG, kidding_date: KIDDING_DATE, days_before: 0, due_date: KIDDING_DATE },
    };
    expect(resolveTaskTitle(due, "te")).toContain("రాత్రంతా ప్రసవ గమనింపు");
    expect(resolveTaskTitle(due, "te")).not.toContain("పొదుగు నిండిందా");
    expect(resolveTaskTitle(due, "en")).toContain("labor watch through the night");
  });

  it("checks the placenta and the udder after kidding, in farm words", () => {
    const telugu = resolveTaskTitle(
      { title: "fallback", title_key: "post_kidding_dam_check", title_args: { tag: TAG, due_date: "2026-12-21" } },
      "te",
    );
    expect(telugu).toContain("మాయ పడిందా");
    expect(telugu).toContain("పొదుగు");
    expect(telugu).toContain("పొదుగు వాపు");
    for (const wrong of ["జొన్న", "ప్లాసెంటా", "జరాయు"]) expect(telugu).not.toContain(wrong);
  });

  it("tells the cleaner to remove and relay bedding, not a crowbar", () => {
    const telugu = resolveTaskTitle(
      { title: "fallback", title_key: "kidding_stall_cleanout", title_args: { tag: TAG, due_date: "2026-12-21" } },
      "te",
    );
    // Both halves of the instruction (remove soiled, lay dry) name bedding.
    expect(telugu.match(/గడ్డి పరుపు/g)).toHaveLength(2);
    expect(telugu).not.toContain("గడ్డపార");
  });

  it("lists colostrum and the weigh sling in the birthing kit", () => {
    const telugu = resolveTaskTitle(
      {
        title: "fallback",
        title_key: "birthing_kit_check",
        title_args: { tag: TAG, kidding_date: KIDDING_DATE, due_date: "2026-12-13" },
      },
      "te",
    );
    expect(telugu).toContain("జున్ను పాలు");
    expect(telugu).toContain("బరువు తూచే జోలె");
    for (const wrong of ["బరువు వేలు", "కొలోస్ట్రమ్", "కొలస్ట్రమ్"]) expect(telugu).not.toContain(wrong);
    expect(telugu).not.toContain(KIDDING_DATE);
  });

  it("says colostrum in the kid-support duty", () => {
    const telugu = resolveTaskTitle(
      { title: "fallback", title_key: "kid_support", title_args: { tag: TAG, due_date: "2026-12-21" } },
      "te",
    );
    expect(telugu).toContain("జున్ను పాల");
    expect(telugu).not.toMatch(/కొల[ోొ]?స్ట్రమ్/);
  });
});

describe("routine and quarantine duties", () => {
  const render = (title_key: string, language: "en" | "te", title_args: Record<string, unknown> = {}) =>
    resolveTaskTitle({ title: `FALLBACK ${title_key}`, title_key, title_args }, language);

  it("sweeps the feed troughs, not clumps, before the morning feed", () => {
    expect(render("morning_feed_routine", "te")).toContain("దాణా తొట్లు ఊడ్చండి");
    expect(render("morning_feed_routine", "te")).not.toContain("దుబ్బులు");
  });

  it("disinfects the shed without the stray 'nail' word", () => {
    expect(render("shed_disinfection_round", "te")).toBe(
      `షెడ్ క్రిమిసంహారక రౌండ్ — క్రిమిసంహారక మందు + సున్నం; ప్రసూతి ${TE_PEN.onMany} ప్రత్యేక శ్రద్ధ`,
    );
    expect(render("shed_disinfection_round", "en")).toBe(
      "Shed disinfection round — disinfect + lime; extra attention to kidding pens",
    );
  });

  it("points quarantine days 1–3 at the feeding plan in words a worker knows", () => {
    // quarantine-v2 re-baseline (R6): stover to appetite and the feeding
    // plan's ration, never a rule that contradicts the plan.
    const telugu = render("quarantine_rest", "te", { batch_id: 7, day: 1, due_date: "2026-11-16" });
    expect(telugu).toContain("ఎండు మేత (చొప్ప)");
    expect(telugu).toContain("మేత ప్రణాళికలో చూపినదే పెట్టండి");
    expect(telugu).not.toContain("దృఢమేత");
    expect(render("quarantine_rest", "en")).toBe(
      "Days 1–3: rest — stover to appetite, electrolyte or jaggery water; feed what the feeding plan shows",
    );
  });

  it("orders quarantine work last, not 'walk them last'", () => {
    const telugu = render("quarantine_arrival_inspection", "te");
    expect(telugu).toContain("మిగతా అన్ని మేకల తర్వాత చివర్లో");
    expect(telugu).toContain("బూట్లు");
    expect(telugu).not.toContain("నడపండి");
  });

  it("names no raw event code on the quarantine dung duties", () => {
    // quarantine-v2 re-baseline: the day-13 fecal exam duty is gone; the
    // day-1 sample and the day-18 counts name the lab's egg counts.
    for (const key of ["quarantine_dung_sample", "quarantine_dung_counts"]) {
      for (const language of ["en", "te"] as const) {
        expect(render(key, language, { batch_id: 7 })).not.toContain("FECAL_EXAM");
      }
    }
    expect(render("quarantine_dung_counts", "te", { batch_id: 7 })).toContain("పురుగుల గుడ్ల లెక్క");
    expect(enumLabel("eventType", "FECAL_EXAM", "en")).not.toBe("FECAL_EXAM");
  });

  it.each([
    "quarantine_et_dose1",
    "quarantine_ppr_vaccine",
    "quarantine_goat_pox_vaccine",
    "quarantine_hs_vaccine",
    "quarantine_et_booster",
  ])("writes the subcutaneous route of %s in Telugu and English words", (key) => {
    // quarantine-v2 re-baseline: the English says 'under the skin' too (no SC).
    const telugu = render(key, "te", { batch_id: 7 });
    expect(telugu).toContain("చర్మం కింద");
    expect(telugu).not.toMatch(/\bSC\b/);
    expect(telugu).not.toContain("కిల్డ్");
    expect(render(key, "en", { batch_id: 7 })).toContain("under the skin");
  });

  it("calls the flushing period a time, not a window frame", () => {
    expect(render("rebreed", "te", { tag: TAG })).toContain("ఫ్లషింగ్ సమయం");
    expect(render("rebreed", "te", { tag: TAG })).not.toContain("కిటకీ");
  });

  it("spells hoof as గిట్ట in the trimming round", () => {
    expect(render("hoof_trimming_round", "te")).toContain("గిట్టల కత్తిరింపు");
    expect(render("hoof_trimming_round", "te")).not.toContain("గిట్టు");
  });
});
