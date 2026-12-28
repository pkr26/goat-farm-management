/**
 * te-fu-02 independent verification: the Telugu deworming word, the
 * Deworming programme label, the quarantine schedule's dose list and the
 * frontend-03 riders, checked against the catalogs themselves.
 *
 * Written by the cluster's independent tester from the spec, not from the
 * implementer's tests. It aims at what a rule keyed on one spelling misses:
 * - the insecticide word in every spelling (పురుగుల మందు, పురుగుమందు, పురుగు
 *   మందు) and the health pages' old నులిపురుగు మందు, in the catalog and in
 *   every Telugu enum label;
 * - the deworming word used for anything that is not deworming (the Butox
 *   spray round above all), and the provisional alternative leaking in;
 * - placeholders lost in a changed string;
 * - the quarantine warnings' dose list, item by item, against the programme
 *   labels the duty titles use;
 * - the native-review packet holding every string the cluster changed, with
 *   its current Telugu and a te-fu-02 flag (the owner's sign-off list).
 *
 * Every te string here awaits the owner's native-speaker review.
 */

import { describe, expect, it } from "vitest";

import { enumCodes, enumLabel, teluguEnumLabel, type EnumKind } from "@/lib/enum-labels";

import en, { type MessageKey } from "./en";
import { markdownCell, NATIVE_REVIEW_FLAGS, reviewSections } from "./review-packet";
import te from "./te";
import { TE_CORE_TERMS, TE_PEN } from "./te-glossary";

const EN = en as Readonly<Record<MessageKey, string>>;
const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN_KEYS = Object.keys(EN) as MessageKey[];
const TE_ENTRIES = Object.entries(TE) as [MessageKey, string][];

const { deworm, dip, herd } = TE_CORE_TERMS;
const DEWORM = "నులిపురుగుల మందు";

/** Every enum kind enum-labels.ts defines (the EnumKind union). */
const ENUM_KINDS: readonly EnumKind[] = [
  "sex",
  "source",
  "status",
  "kidStatus",
  "ease",
  "shift",
  "method",
  "eventType",
  "birthType",
  "txCategory",
  "txType",
  "taskStatus",
  "adminRoute",
  "taskCategory",
  "mortalityCause",
  "outcome",
  "lossCause",
  "disposalMethod",
  "insuranceStatus",
  "restrictionAction",
  "screeningReviewStatus",
  "bucket",
];

/** Every Telugu enum label, as "kind.CODE" → label. */
const TE_ENUM_ENTRIES: readonly [string, string][] = ENUM_KINDS.flatMap((kind) =>
  enumCodes(kind).flatMap((code): [string, string][] => {
    const label = teluguEnumLabel(kind, code);
    return label === undefined ? [] : [[`${kind}.${code}`, label]];
  }),
);

/** The English label of a "kind.CODE" enum entry. */
function enumEnglish(entry: string): string {
  const [kind, code] = entry.split(".") as [EnumKind, string];
  return enumLabel(kind, code, "en");
}

/** Every Telugu value the user can see: the catalog and the enum labels,
 * each with its English source. */
const ALL_TELUGU: readonly { key: string; en: string; te: string }[] = [
  ...TE_ENTRIES.map(([key, value]) => ({ key, en: EN[key], te: value })),
  ...TE_ENUM_ENTRIES.map(([key, value]) => ({ key, en: enumEnglish(key), te: value })),
];

/** The English that talks about deworming: deworm, dewormed, deworming(s),
 * dewormer(s), de-worm, wormer. */
const DEWORM_ENGLISH = /\bde-?worm|\bwormers?\b/i;

/** quarantine-v2 re-baseline: the protocol v2's English says 'drench' for the
 * quarantine dewormer (the four drugs, the catch-up, the fluke drench), which
 * the Telugu writes with the deworming word. */
const DEWORM_OR_DRENCH_ENGLISH = /\bde-?worm|\bwormers?\b|\bdrench(?:es|ed|ing)?\b|\bre-drench\b/i;

/** The insecticide word in any spelling, never preceded by నులి. */
const INSECTICIDE = /(?<!నులి)పురుగు(?:ల)?\s*మందు/u;

/** The health pages' old form: నులిపురుగు without its ల, spaced or joined. */
const OLD_DEWORM = /నులిపురుగు(?!ల)\s*మందు/u;

/** The keys te-fu-02 changed or added in te.ts (from the diff against its
 * base snapshot). */
const CHANGED_KEYS: readonly MessageKey[] = [
  "screening.check.description",
  "tasks.form.animalHelp",
  "taskGen.kid_weaning_parasite_check",
  "taskGen.deworming_round",
  "taskGen.quarantine_deworm",
  // quarantine-v2 re-baseline: taskGen.quarantine_fecal_exam is gone (the
  // protocol v2 has no day-13 fecal exam).
  "health.page.description",
  "health.log.emptyDescription",
  // health-fu-04 rewrote serverErrors.healthBeforePurchaseOther (it names the
  // animal and no longer mentions deworming), so its row carries health-fu-04's
  // flag, not te-fu-02's.
  "animalDetail.healthEvents.emptyDescription",
  "purchases.dialog.createAnimalsHint",
  "purchases.form.historyHint",
  "finance.loading",
  "finance.loadFailed",
  "finance.retry",
  "animals.validation.workflowBuckets",
  "kidding.dialog.navelLabel",
  "health.round.quarantineAddWarning",
  "health.round.quarantineAddWarningLater",
  "simulation.help.field.sales.festival_hold_months",
  "simulation.help.field.costs.vet_per_animal_per_year",
  "taskGen.programme.deworming",
];

function placeholders(text: string): string[] {
  return [...text.matchAll(/\{(\w+)\}/g)].map((match) => match[1]!).sort();
}

describe("one Telugu word for deworming (te-fu-02 D1, independent)", () => {
  it("chooses నులిపురుగుల మందు, rejects the insecticide word and keeps నట్టల మందు as the alternative", () => {
    expect(deworm.word).toBe(DEWORM);
    expect(deworm.rejected).toContain("పురుగుల మందు");
    expect(deworm.alternative).toBe("నట్టల మందు");
    // The pattern this file uses must pass the glossary word and its plural,
    // and catch the insecticide in each spelling.
    for (const ok of [DEWORM, `${DEWORM}లు`, `${DEWORM}ల ఖర్చు`, "పురుగుల పరీక్ష"]) {
      expect(INSECTICIDE.test(ok), ok).toBe(false);
      expect(OLD_DEWORM.test(ok), ok).toBe(false);
    }
    for (const bad of ["పురుగుల మందు", "పురుగుమందుల ఖర్చు", "పురుగు మందు", "పురుగులమందు"]) {
      expect(INSECTICIDE.test(bad), bad).toBe(true);
    }
    for (const bad of ["నులిపురుగు మందులు", "నులిపురుగుమందు"]) {
      expect(OLD_DEWORM.test(bad), bad).toBe(true);
    }
  });

  it("renders every English mention of deworming, enum labels included, with the glossary word", () => {
    const sources = ALL_TELUGU.filter((row) => DEWORM_ENGLISH.test(row.en));
    // Both enum labels and the catalog's deworming strings.
    expect(sources.map((row) => row.key)).toEqual(
      expect.arrayContaining(["eventType.DEWORMING", "taskCategory.DEWORMING", "taskGen.deworming_round"]),
    );
    // 16 since health-fu-04 rewrote serverErrors.healthBeforePurchaseOther
    // without the deworming word (it was 17).
    expect(sources.length).toBeGreaterThanOrEqual(16);
    const missing = sources.filter((row) => !row.te.includes(DEWORM)).map((row) => `${row.key}: ${row.te}`);
    expect(missing).toEqual([]);
    // No English deworming string is left untranslated.
    const untranslated = EN_KEYS.filter((key) => DEWORM_ENGLISH.test(EN[key]) && TE[key] === undefined);
    expect(untranslated).toEqual([]);
  });

  it("never calls the dewormer insecticide, in any spelling, in the catalog or an enum label", () => {
    const problems = ALL_TELUGU.filter((row) => INSECTICIDE.test(row.te)).map((row) => `${row.key}: ${row.te}`);
    expect(problems).toEqual([]);
  });

  it("leaves no health page on the old నులిపురుగు మందు form", () => {
    const problems = ALL_TELUGU.filter((row) => OLD_DEWORM.test(row.te)).map((row) => `${row.key}: ${row.te}`);
    expect(problems).toEqual([]);
  });

  it("uses the deworming word only where the English is about deworming", () => {
    const strays = ALL_TELUGU.filter(
      (row) => row.te.includes("నులిపురుగు") && !DEWORM_OR_DRENCH_ENGLISH.test(row.en),
    ).map((row) => `${row.key}: ${row.en}`);
    expect(strays).toEqual([]);
  });

  it("keeps the Butox spray round, the spraying chip and the foot bath off the deworming word", () => {
    for (const value of [
      TE["taskGen.ectoparasite_spray_round"]!,
      enumLabel("taskCategory", "SPRAYING", "te"),
      enumLabel("eventType", "FOOTBATH", "te"),
    ]) {
      expect(value).not.toContain("నులిపురుగు");
      expect(INSECTICIDE.test(value), value).toBe(false);
    }
  });

  it("writes the provisional word only, never the alternative, until the crew word test picks one", () => {
    const alternative = ALL_TELUGU.filter((row) => row.te.includes(deworm.alternative)).map((row) => row.key);
    expect(alternative).toEqual([]);
  });

  it("labels deworming the same on the health form, the duty chip and the herd round, in both languages", () => {
    expect(enumLabel("eventType", "DEWORMING", "te")).toBe(DEWORM);
    expect(enumLabel("taskCategory", "DEWORMING", "te")).toBe(DEWORM);
    expect(TE["taskGen.programme.deworming"]).toBe(DEWORM);
    expect(enumLabel("eventType", "DEWORMING", "en")).toBe("Deworming");
    expect(enumLabel("taskCategory", "DEWORMING", "en")).toBe("Deworming");
    expect(EN["taskGen.programme.deworming"]).toBe("Deworming");
  });

  it("uses the plural నులిపురుగుల మందులు where the English lists treatments", () => {
    for (const key of [
      "health.page.description",
      "health.log.emptyDescription",
      "animalDetail.healthEvents.emptyDescription",
      "purchases.form.historyHint",
    ] as const) {
      expect(TE[key], key).toContain(`${DEWORM}లు`);
    }
    expect(TE["simulation.help.field.costs.vet_per_animal_per_year"]).toContain(`${DEWORM}ల ఖర్చు`);
  });

  it("keeps the worm check a check and doses only the kids the results or the vet call for", () => {
    const value = TE["taskGen.kid_weaning_parasite_check"]!;
    expect(value.startsWith("పాలు మాన్పించే రోజు పురుగుల పరీక్ష: {tag} పిల్లలు")).toBe(true);
    // kidding-litter-and-colostrum re-baseline (register LITTER-CHECKS): the
    // decided rule (400 eggs per gram: every kid; else FAMACHA 3+) in place
    // of "the kids the results or the vet call for".
    expect(value).toContain(`గ్రాముకు 400 లేదా ఎక్కువ గుడ్లు ఉంటే ప్రతి పిల్లకు ${DEWORM}`);
    // Exactly one dewormer mention: the check itself is not a dose.
    expect(value.split(DEWORM).length - 1).toBe(1);
  });
});

describe("the strings te-fu-02 changed keep their meaning and their placeholders", () => {
  it.each(CHANGED_KEYS)("%s has the English placeholders, no more and no fewer", (key) => {
    const value = TE[key];
    expect(value, key).toBeDefined();
    expect(placeholders(value!)).toEqual(placeholders(EN[key]));
  });

  it("changed no English text beyond the new programme label", () => {
    // health-08-worm-checks rewrote the round as the worm check (register Q8,
    // CAL-DEWORMING): its English deworms only the goats and pens the rules
    // pick, so the Telugu keeps the deworming word.
    expect(EN["taskGen.deworming_round"]).toBe(
      "Worm check ({month} {year}) — FAMACHA and Five Point Check, every goat from 1 month (list: 2 months+); one pooled dung sample per pen; deworm only by the rules: kid pens by the 3rd, all by the 5th",
    );
    // quarantine-v2 re-baseline: the day-4 duty is the four-drug quarantine drench.
    expect(EN["taskGen.quarantine_deworm"]).toBe(
      "Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel (leave out a drug the app marks for a goat; no levamisole for a doe whose udder is filling)",
    );
    expect(EN["kidding.dialog.navelLabel"]).toBe("{young} {index} navel dipped (7% iodine)");
    expect(EN["finance.loading"]).toMatch(/^Loading/);
  });
});

describe("the quarantine warnings name the schedule's doses as the duty titles do (te-fu-02 D3)", () => {
  /** The dose list between 'షెడ్యూల్‌లో' and 'వేస్తారు'. */
  function doseList(value: string): string[] {
    const match = /బ్యాచ్ షెడ్యూల్‌లో (.+?) వేస్తారు/u.exec(value);
    expect(match, value).not.toBeNull();
    return match![1]!.split(", ");
  }

  it.each(["health.round.quarantineAddWarning", "health.round.quarantineAddWarningLater"] as const)(
    "%s lists deworming, PPR, ET + tetanus, Goat Pox and FMD by their programme labels",
    (key) => {
      expect(doseList(TE[key]!)).toEqual([
        DEWORM,
        TE["taskGen.programme.ppr"],
        `${TE["taskGen.programme.et"]} + ధనుర్వాతం`,
        TE["taskGen.programme.goat_pox"],
        TE["taskGen.programme.fmd"],
      ]);
      expect(TE[key]).toContain("గాలికుంటు (FMD)");
      expect(TE[key]).toContain("చిటుకు రోగం (ET) + ధనుర్వాతం");
      // The English list is the same five, in the same order.
      expect(EN[key]).toContain("deworming, PPR, ET + Tetanus, Goat Pox and FMD");
    },
  );

  it("keeps the rest of each warning as it was: the vet's order, the catch-up and the later round", () => {
    const open = TE["health.round.quarantineAddWarning"]!;
    expect(open).toContain("ఒక క్యాచ్-అప్ రౌండ్ అడుగుతుంది");
    expect(open).toContain("షెడ్యూల్‌లో లేని టీకాను పశువైద్యుడు చెబితేనే ఇప్పుడు చేర్చండి.");
    const later = TE["health.round.quarantineAddWarningLater"]!;
    expect(later).toContain("తర్వాతి రౌండ్ లిస్టులో ఇది వస్తుంది");
    expect(later).not.toContain("క్యాచ్-అప్");
    expect(later).toContain("షెడ్యూల్‌లో లేని టీకాను పశువైద్యుడు చెబితేనే ఇప్పుడు చేర్చండి.");
  });
});

describe("the frontend-03 riders (te-fu-02, independent)", () => {
  it("R1: sends the walkthrough to each pen, and no Telugu string says 'go to the toilet'", () => {
    const value = TE["screening.check.description"]!;
    expect(value.startsWith(`ఒక్కో ${TE_PEN.one} దగ్గరికి వెళ్లండి: ${TE_PEN.one} ఎంచుకుని`)).toBe(true);
    const toilet = TE_ENTRIES.filter(([, text]) => text.includes(`${TE_PEN.to} వెళ్ల`)).map(([key]) => key);
    expect(toilet).toEqual([]);
  });

  it("R2: asks whether the navel was dipped, while the history still states what was done", () => {
    const label = TE["kidding.dialog.navelLabel"]!;
    expect(label).toBe(`{young} {index} బొడ్డు తాడును 7% అయోడిన్‌లో ${dip.word}ారా?`);
    expect(TE["kidding.history.navelYes"]).toBe(`బొడ్డు తాడు అయోడిన్‌లో ${dip.word}ారు`);
    expect(TE["kidding.history.navelNo"]).toBe(`బొడ్డు తాడు అయోడిన్‌లో ${dip.word}లేదు`);
  });

  it("R4: names each workflow pen by its own pen label in the refusal", () => {
    const value = TE["animals.validation.workflowBuckets"]!;
    expect(value).toContain(enumLabel("bucket", "RECOVERY", "te"));
    expect(value).toContain(enumLabel("bucket", "DELIVERY", "te"));
    expect(value).toContain(`${TE_PEN.toMany} `);
    expect(value).not.toContain("రికవరీ");
    expect(EN["animals.validation.workflowBuckets"]).toMatch(/recovery/i);
  });

  it("R5: calls the finance page by its nav and title word while it loads, fails and retries", () => {
    const word = TE["nav.finance"]!;
    expect(TE["finance.title"]).toBe(word);
    for (const key of ["finance.loading", "finance.loadFailed", "finance.retry"] as const) {
      expect(TE[key]!.startsWith(`${word} `), key).toBe(true);
      expect(TE[key], key).not.toContain("ఫైనాన్స్");
    }
    // The loading line keeps its ellipsis, the failure its full stop.
    expect(TE["finance.loading"]!.endsWith("…")).toBe(true);
    expect(TE["finance.loadFailed"]!.endsWith(".")).toBe(true);
  });

  it("R6: keeps the festival price, the festival month, the Bakrid clause and the 0 setting", () => {
    const value = TE["simulation.help.field.sales.festival_hold_months"]!;
    for (const part of ["పండుగ ధరకు", "పండుగ నెలలో", "బక్రీద్", "తెలంగాణ", "మగ పిల్ల", "0 అంటే"]) {
      expect(value, part).toContain(part);
    }
    // The herd word itself, not మందు (medicine) or మందం (thickness).
    expect(value).toMatch(new RegExp(`${herd.word}(?![\\u0C02\\u0C03\\u0C3E-\\u0C56])`, "u"));
    expect(value).not.toMatch(/మందం/u);
  });
});

describe("the native-review packet holds every string te-fu-02 changed (the owner's sign-off list)", () => {
  const rows = reviewSections().flatMap((section) => section.rows);

  it.each([...CHANGED_KEYS, "taskCategory.DEWORMING"])("%s has one row with its current Telugu, flagged te-fu-02", (key) => {
    const matching = rows.filter((row) => row.key === key);
    expect(matching.length, key).toBe(1);
    const row = matching[0]!;
    const current = key.startsWith("taskCategory.")
      ? enumLabel("taskCategory", key.split(".")[1]!, "te")
      : TE[key as MessageKey];
    expect(row.te).toBe(current);
    expect(row.flags.some((flag) => flag.includes("te-fu-02")), key).toBe(true);
    // The Markdown cell is the same Telugu, escaped.
    expect(markdownCell(row.te ?? "")).toContain(current!.slice(0, 8));
  });

  it("points the reviewer at the health form's deworming label from the duty chip's row", () => {
    const notes = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === "taskCategory.DEWORMING")
      .map((flag) => flag.note)
      .join(" ");
    expect(notes).toContain("eventType.DEWORMING");
    expect(notes).toContain(deworm.alternative);
  });

  it("flags health.round.targetLeft for the నుంచి / నుండి choice, on a value that still says నుండి", () => {
    const row = rows.find((candidate) => candidate.key === "health.round.targetLeft");
    expect(row?.te).toContain("నుండి");
    expect(row?.flags.join(" ")).toMatch(/నుంచి/u);
  });

  it("flags the kidding words that change together: the birth-due chip, the nav and the kidding watch", () => {
    const flags = (key: string) => rows.find((row) => row.key === key)?.flags.join(" ") ?? "";
    expect(flags("taskCategory.KIDDING_DUE")).toContain(TE["nav.kidding"]!);
    expect(flags("owner.overview.watch")).toContain("కిడ్డింగ్ వాచ్");
    expect(flags("owner.overview.description")).toContain("కిడ్డింగ్ వాచ్");
    for (const key of ["taskGen.kidding_watch", "taskGen.kidding_watch_due", "taskCategory.KIDDING_WATCH"]) {
      expect(flags(key), key).toContain("owner.overview.watch");
    }
  });
});
