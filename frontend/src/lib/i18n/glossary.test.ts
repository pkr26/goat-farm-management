/**
 * Telugu livestock glossary (frontend-01): the husbandry words a worker acts
 * on use one canonical farm word everywhere, and the known mistranslations
 * (udder as sorghum, bedding as crowbar, feed bunks as clumps, …) can never
 * come back. Each rule keys on the English source text, so a new string that
 * mentions the term is held to the same word.
 *
 * The core-term glossary (frontend-03) is the second half of this file: pen,
 * herd, heat, withdrawal, duty, dip and (te-fu-02) deworming each have one
 * farm word, chosen once in te-glossary.ts, and ఫారం means the farm, never a
 * form.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { programmeLabel } from "@/lib/task-title";

import en, { type MessageKey } from "./en";
import te from "./te";
import { TE_CORE_TERMS, TE_PEN, TE_PEN_REJECTED } from "./te-glossary";

const EN = en as Readonly<Record<MessageKey, string>>;
const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const KEYS = Object.keys(EN) as MessageKey[];
const TE_ENTRIES = Object.entries(TE) as [MessageKey, string][];

interface TermRule {
  /** The English term, for failure messages. */
  term: string;
  /** Matches an English value that mentions the term. */
  source: RegExp;
  /** The canonical Telugu word (or stem) the translation must contain, or a
   * pattern it must match when a bare stem would also match another word
   * (te-fu-03: మాన is inside అనుమానం, 'suspicion'). */
  canonical: string | RegExp;
  /** Renderings that mean something else and must never reappear. */
  banned: readonly (string | RegExp)[];
}

/** The weaning word in each form the catalog writes (te-fu-03). */
const WEAN_WORD = /మాన(?:ిన|్పి|్ప|ే|క)/u;

const TERM_RULES: readonly TermRule[] = [
  // జొన్న is sorghum (the catalog's own feed word); udder is పొదుగు.
  { term: "udder", source: /\budders?\b/i, canonical: "పొదుగు", banned: ["జొన్న"] },
  // తొక (short o) is peel or rind; tail is తోక. తొక్క (peel) is not a tail either.
  { term: "tail-head", source: /\btail-head\b/i, canonical: "తోక", banned: [/తొక/] },
  // గడ్డపార is a crowbar.
  {
    term: "bedding",
    source: /\bbedding\b|\bre-bed\b/i,
    canonical: "గడ్డి పరుపు",
    banned: ["గడ్డపార"],
  },
  // దుబ్బులు are bush or grass clumps.
  { term: "feed bunks", source: /\bbunks?\b/i, canonical: "దాణా తొట్ల", banned: ["దుబ్బులు"] },
  // బరువు వేలు reads as 'weight finger'.
  {
    term: "weigh sling",
    source: /\bweigh sling\b/i,
    canonical: "బరువు తూచే జోలె",
    banned: ["బరువు వేలు"],
  },
  // Farm workers say జున్ను పాలు; the transliterations mean nothing to them.
  {
    term: "colostrum",
    source: /\bcolostrum\b/i,
    canonical: "జున్ను పాల",
    banned: ["కొలస్ట్రమ్", "కొలోస్ట్రమ్", "కొలొస్ట్రమ్"],
  },
  // Farmers say మాయ; జరాయు is bookish and ప్లాసెంటా a transliteration.
  {
    term: "placenta",
    source: /\bplacenta\b/i,
    canonical: "మాయ",
    banned: ["జరాయు", "ప్లాసెంటా"],
  },
  // A bare మాస్టైటిస్ gives a Telugu-only worker no udder cue at all.
  { term: "mastitis", source: /\bmastitis\b/i, canonical: "పొదుగు వాపు", banned: [] },
  // 'పాలు తొలగించండి' reads as 'remove the milk'; weaning is పాలు మాన్పించడం,
  // and a weaned kid (a weaner) is పాలు మానిన పిల్ల. The planner and
  // simulation said పాలవిడిచిన / పాల విడిచడం (te-fu-01). te-fu-03: the bare
  // stem మాన is also inside అనుమానం ('suspicion', as in a suspected
  // mastitis), so the rule names the weaning forms: మానిన, మాన్పి(ంచ…),
  // మాన్ప, మానే and మానక.
  {
    term: "wean",
    source: /\bwean(s|ed|ing|ers?)?\b/i,
    canonical: WEAN_WORD,
    banned: ["పాలు తొలగి", "పాల విడిచ", "పాలవిడిచ"],
  },
  // Hoof is గిట్ట (plural గిట్టలు); గిట్టు is a misspelling.
  { term: "hoof", source: /\bhoo(f|ves)\b/i, canonical: "గిట్ట", banned: ["గిట్టు"] },
  // quarantine-v2 re-baseline: the rest duty's 'zero grain' rule is gone (R6:
  // the duty points to the feeding plan and never contradicts it), so no
  // English value names it; దృఢమేత stays banned everywhere (below).
  // 'handle quarantine animals LAST' is about the order of work, not walking them.
  {
    term: "handle … LAST",
    source: /\bhandle quarantine animals LAST\b/,
    canonical: "చివర్లో",
    banned: ["చివరగా నడపండి"],
  },
  // One spelling of tablet (23 uses at the time of the fix against 2).
  { term: "tablet", source: /\btablets?\b/i, canonical: "టాబ్లెట్", banned: ["ట్యాబ్లెట్"] },
  // One spelling of PIN: Telugu script, never the Latin abbreviation.
  { term: "PIN", source: /\bPINs?\b/, canonical: "పిన్", banned: [/\bPINs?\b/] },
  // te-fu-01: disinfected is క్రిమిసంహారం, as the stall and shed duties say;
  // శుభ్రం చేసిన alone is only 'cleaned' (the birthing kit's scissors).
  { term: "disinfect", source: /\bdisinfect(ed|ion)?\b/i, canonical: "క్రిమిసంహార", banned: [] },
  // te-fu-01: Goat Pox is మేకల మశూచి (the duty titles' word); మేక మచ్చలు is
  // 'goat spots'.
  { term: "Goat Pox", source: /Goat Pox/, canonical: "మేకల మశూచి", banned: ["మేక మచ్చల"] },
];

/** Mistranslations banned from every Telugu value, whatever its English says. */
const BANNED_EVERYWHERE: readonly { text: string | RegExp; why: string }[] = [
  { text: "గోరు శెడ్", why: "గోరు is a nail: the shed disinfection round" },
  // "సెటప్ చేయండి" starts with the same letters, so only the bare negative fails.
  { text: /సెటప్ చేయం(?!డ)/, why: "the negative 'we won't set up', not the imperative" },
  { text: "FECAL_EXAM", why: "a raw event code; use the health form's own label" },
  { text: "ట్యాబ్లెట్", why: "tablet is spelled టాబ్లెట్" },
  { text: /\bPINs?\b/, why: "PIN is spelled పిన్" },
  { text: "దృఢమేత", why: "not a farm word; concentrate is దాణా" },
  { text: "కిటకీ", why: "a physical window, not the flushing window" },
  { text: "కిల్డ్", why: "an unexplained transliteration of 'killed'" },
];

function contains(value: string, pattern: string | RegExp): boolean {
  return typeof pattern === "string" ? value.includes(pattern) : pattern.test(value);
}

describe("Telugu livestock glossary", () => {
  for (const rule of TERM_RULES) {
    it(`renders '${rule.term}' with its canonical farm word`, () => {
      const sources = KEYS.filter((key) => rule.source.test(EN[key]));
      // The rule must still bite: every term is in use somewhere.
      expect(sources.length, rule.term).toBeGreaterThan(0);
      const problems: string[] = [];
      for (const key of sources) {
        const value = TE[key];
        if (value === undefined) {
          problems.push(`${key}: no Telugu translation`);
          continue;
        }
        if (rule.canonical !== "" && !contains(value, rule.canonical)) {
          problems.push(`${key}: missing ${String(rule.canonical)} — ${value}`);
        }
        for (const banned of rule.banned) {
          if (contains(value, banned)) problems.push(`${key}: uses ${String(banned)} — ${value}`);
        }
      }
      expect(problems).toEqual([]);
    });
  }

  it("keeps the known mistranslations out of every Telugu value", () => {
    const problems: string[] = [];
    for (const [key, value] of TE_ENTRIES) {
      for (const { text, why } of BANNED_EVERYWHERE) {
        if (contains(value, text)) problems.push(`${key}: ${String(text)} (${why})`);
      }
    }
    expect(problems).toEqual([]);
  });

  it("writes the injection route in Telugu in the generated duty titles", () => {
    const latin = TE_ENTRIES.filter(
      ([key, value]) => key.startsWith("taskGen.") && /\bSC\b/.test(value),
    ).map(([key, value]) => `${key}: ${value}`);
    expect(latin).toEqual([]);
    // quarantine-v2 re-baseline: the protocol's subcutaneous doses (ET + TT,
    // PPR, goat pox, HS) say so in words a worker reads, FMD goes deep in the
    // neck muscle, and the drench is all by mouth (no ivermectin injection).
    for (const key of [
      "taskGen.quarantine_et_dose1",
      "taskGen.quarantine_et_booster",
      "taskGen.quarantine_ppr_vaccine",
      "taskGen.quarantine_goat_pox_vaccine",
      "taskGen.quarantine_hs_vaccine",
      "taskGen.quarantine_hs_booster",
    ] as const) {
      expect(TE[key], key).toContain("చర్మం కింద");
    }
    for (const key of ["taskGen.quarantine_fmd_vaccine", "taskGen.quarantine_fmd_booster"] as const) {
      expect(TE[key], key).toContain("మెడ కండరంలో లోతుగా");
      expect(EN[key], key).toContain("deep in the neck muscle");
    }
    expect(TE["taskGen.quarantine_deworm"]).toContain("నోటి ద్వారా");
    expect(TE["taskGen.quarantine_deworm"]).not.toContain("ఇంజెక్షన్");
  });

  it("names no raw event code in the quarantine dung duties (quarantine-v2 re-baseline)", () => {
    // The day-13 fecal exam duty is gone: the day-18 counts close as done in
    // round A (their results form is round B), and the day-1 sample too.
    for (const key of ["taskGen.quarantine_dung_sample", "taskGen.quarantine_dung_counts"] as const) {
      expect(EN[key], key).not.toContain("FECAL_EXAM");
      expect(TE[key], key).not.toContain("FECAL_EXAM");
    }
    expect(TE["taskGen.quarantine_dung_counts"]).toContain("పురుగుల గుడ్ల లెక్క");
  });

  it("spells out the corrected shed, tablet-setup and quarantine instructions", () => {
    // frontend-03: the kidding pens are దొడ్లు, the one pen word (was గదులు, rooms).
    expect(TE["taskGen.shed_disinfection_round"]).toBe(
      `షెడ్ క్రిమిసంహారక రౌండ్ — క్రిమిసంహారక మందు + సున్నం; ప్రసూతి ${TE_PEN.onMany} ప్రత్యేక శ్రద్ధ`,
    );
    expect(TE["worker.setup.title"]).toBe("ఈ టాబ్లెట్‌ను సెటప్ చేయండి");
    // quarantine-v2 re-baseline (R6): the rest duty points to the feeding
    // plan and never contradicts it.
    expect(TE["taskGen.quarantine_rest"]).toContain("మేత ప్రణాళికలో చూపినదే పెట్టండి");
    expect(TE["taskGen.quarantine_rest"]).not.toContain("దాణా/ధాన్యం అస్సలు");
    expect(TE["taskGen.quarantine_arrival_inspection"]).toContain(
      "క్వారంటైన్ మేకల పనులు మిగతా అన్ని మేకల తర్వాత చివర్లో చేయండి",
    );
  });

  it("labels the weaning and hoof-trimming duty categories with the same words", () => {
    const weaning = enumLabel("taskCategory", "WEANING", "te");
    expect(weaning).toBe("పాలు మాన్పించడం");
    // The weaning-overdue feeding note names the duty the crew sees.
    expect(TE["feeding.plan.weaningOverdue"]).toContain("పాలు మాన్పించ");
    expect(TE["taskGen.wean_kids"]).toContain("పాలు మాన్పించండి");
    expect(enumLabel("taskCategory", "HOOF_TRIMMING", "te")).toBe("గిట్టల కత్తిరింపు");
  });
});

// ---------- te-fu-01: duty and record text ----------

describe("Telugu duty and record text (te-fu-01)", () => {
  it("packs disinfected scissors in the birthing kit, not merely cleaned ones", () => {
    const kit = TE["taskGen.birthing_kit_check"]!;
    expect(EN["taskGen.birthing_kit_check"]).toContain("disinfected scissors");
    expect(kit).toContain("క్రిమిసంహారక మందుతో శుభ్రం చేసిన కత్తెర");
    expect(kit).not.toContain("తువ్వాళ్లు, శుభ్రం చేసిన కత్తెర");
  });

  it("calls the day-100 move a concentrate step-up, not more fodder", () => {
    // PREGNANCY_LATE feeds LACTATING_60_40 (concentrate up from 25% to 40%).
    const title = TE["taskGen.move_to_pregnancy_late"]!;
    expect(title).toContain("దాణా పెంపు");
    expect(title).not.toContain("పశుగ్రాసం");
  });

  it("sends a kid too young for its first doses to a later month's round, not next month's", () => {
    const title = TE["taskGen.young_stock_first_dose_round"]!;
    expect(title).toContain("తర్వాతి నెలల రౌండ్లలో");
    expect(title).not.toContain("తర్వాతి నెల రౌండ్‌లో");
  });

  it("names Goat Pox in the purchase batch's protocol hint", () => {
    const hint = TE["purchases.dialog.createAnimalsHint"]!;
    // quarantine-v2 re-baseline: PPR, goat pox and FMD on day 11.
    expect(hint).toContain("11వ రోజు PPR, మేకల మశూచి");
    expect(hint).not.toContain("మచ్చలు");
  });

  it("says నమోదు for recording on the round panel, and nowhere రికార్డ్", () => {
    expect(TE["health.round.finishPendingChange"]).toBe(
      "నమోదు చేసే ముందు రౌండ్ లిస్టులో చేసిన మార్పును పూర్తి చేయండి లేదా తీసివేయండి.",
    );
    expect(TE["pagination.records"]).toBe("నమోదులు");
    expect(TE["breeding.ultrasoundRedirect.description"]).toContain("సంతానోత్పత్తి నమోదు");
    const stray = TE_ENTRIES.filter(([, value]) => value.includes("రికార్డ్")).map(([key]) => key);
    expect(stray).toEqual([]);
  });

  it("keeps the 2-hour colostrum window in the kidding history facts", () => {
    expect(EN["kidding.history.colostrumYes"]).toBe("colostrum within 2 h: yes");
    expect(EN["kidding.history.colostrumNo"]).toBe("colostrum within 2 h: no");
    expect(TE["kidding.history.colostrumYes"]).toBe("2 గంటల్లో జున్ను పాలు తాగింది");
    expect(TE["kidding.history.colostrumNo"]).toBe("2 గంటల్లో జున్ను పాలు తాగలేదు");
  });

  it("capitalises the batch label in the health log like every other batch label", () => {
    expect(EN["health.log.batchTarget"]).toBe("Batch #{id}");
    expect(EN["purchases.detail.title"]).toBe("Batch #{id}");
  });
});

// ---------- frontend-03: the core-term glossary ----------

/** Telugu vowel signs, virama and length marks: a word that continues with
 * one of these is a different word (మంద 'herd' vs మందు 'medicine', మందం
 * 'thickness'; ఎద 'heat' vs ఎదిగే 'growing', ఎదురు 'opposite'). */
const NO_SIGN_AFTER = "(?![\\u0C02\\u0C03\\u0C3E-\\u0C56])";

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function anyOf(words: readonly string[]): RegExp {
  return new RegExp(words.map(escapeRegExp).join("|"), "u");
}

const PEN_FORMS: readonly string[] = Object.values(TE_PEN);
const PEN_WORD = anyOf(PEN_FORMS);

/** Any Telugu-block character: a letter, a vowel sign or the virama. */
const TELUGU_LETTER = "[\\u0C00-\\u0C7F]";

/** The rejected pen renderings. The writing pen (పెన్) counts only as a word
 * of its own: ఓపెన్ (open), పెన్సిలిన్ (penicillin) and పెన్షన్ (pension) are
 * other words (te-fu-02). */
const PEN_REJECTED = new RegExp(
  TE_PEN_REJECTED.map((word) =>
    word === "పెన్" ? `(?<!${TELUGU_LETTER})పెన్(?!సిల|షన్)` : escapeRegExp(word),
  ).join("|"),
  "u",
);

/** The English source with its {placeholders} removed: "{bucket} total"
 * names no pen of its own. */
function englishText(key: MessageKey): string {
  return EN[key].replace(/\{\w+\}/g, "");
}

interface CoreRule {
  /** The English term, for failure messages. */
  term: string;
  /** Matches an English value (placeholders removed) that names the term. */
  source: RegExp;
  /** The canonical Telugu word; every such value must contain it. */
  canonical: RegExp;
  /** The rejected renderings; no Telugu value or enum label may contain them. */
  banned: RegExp;
  /** Keys whose English names the term in another sense, or whose Telugu
   * paraphrase does not need the word, with the reason. */
  exempt?: Readonly<Partial<Record<MessageKey, string>>>;
}

const { herd, heat, withdrawal, duty, dip, deworm } = TE_CORE_TERMS;

/** The insecticide word, never the dewormer (te-fu-02, widened in te-fu-03). */
const DEWORM_BANNED = /(?<!నులి)పురుగు(?:ల)?\s*మందు/u;

const CORE_RULES: readonly CoreRule[] = [
  {
    term: "pen (bucket)",
    source: /\b(?:buckets?|pens?)\b/i,
    canonical: PEN_WORD,
    banned: PEN_REJECTED,
    exempt: {
      "screening.empty.description":
        "the cloud-storage bucket for photos, not a pen (UI decision 8)",
    },
  },
  {
    term: "herd",
    source: /\bherds?\b/i,
    canonical: new RegExp(`${herd.word}${NO_SIGN_AFTER}`, "u"),
    // మందం is 'thickness', మందాన్ని its object form.
    banned: /మందం|మందాన్ని/u,
    exempt: {
      "simulation.help.field.growth.growth_regime": "planning help: 'managed-herd curve' paraphrased",
      "simulation.help.field.feed.fodder_yield_t_dm_per_acre_year": "planning help: paraphrased",
      "simulation.help.field.costs.labour_per_head_threshold": "planning help: paraphrased",
    },
  },
  {
    term: "heat (oestrus)",
    // Heat stress is the weather, never ఎద.
    source: /\bheat\b(?![-\s]?(?:stress|wave|load))/i,
    canonical: new RegExp(`${heat.word}${NO_SIGN_AFTER}`, "u"),
    banned: /తప్తు/u,
  },
  {
    term: "withdrawal",
    source: /\bwithdrawal\b/i,
    canonical: anyOf([withdrawal.word]),
    banned: /విత్‌?డ్రా/u,
  },
  {
    term: "duty",
    source: /\bdut(?:y|ies)\b/i,
    canonical: anyOf([duty.word, duty.oblique]),
    // విధించ ('imposed', the restriction log) and విధిగా ('compulsorily')
    // are other words; విధి and విధులు for a duty are banned.
    banned: /విధి(?![ంగ])|విధుల|టాస్క్/u,
  },
  {
    term: "dip",
    source: /\bdip(?:s|ped|ping)?\b/i,
    canonical: anyOf([dip.word]),
    banned: /డిప్/u,
  },
  {
    // te-fu-02. 'dewormings' too (the animal page's empty health log).
    term: "deworm",
    source: /\bdeworm(?:s|ed|ings?|ers?)?\b/i,
    // The whole word, so the health pages' నులిపురుగు మందులు cannot return.
    canonical: anyOf([deworm.word]),
    // పురుగుల మందు alone is insecticide, in every spacing and with or without
    // the plural ల (te-fu-03: పురుగుమందుల ఖర్చు, పురుగు మందు). The canonical
    // నులిపురుగుల మందు contains it, hence the lookbehind.
    banned: DEWORM_BANNED,
  },
];

const ENUM_LABELS_SOURCE = readFileSync(join(import.meta.dirname, "..", "enum-labels.ts"), "utf8");
const TE_ENUM_START = ENUM_LABELS_SOURCE.indexOf("const TE_LABELS");
const TE_ENUM_END = ENUM_LABELS_SOURCE.indexOf("export type EnumKind");
/** The Telugu enum maps: everything from TE_LABELS to the kind union. */
const TE_ENUM_SOURCE = ENUM_LABELS_SOURCE.slice(TE_ENUM_START, TE_ENUM_END);

function coreRule(term: string): CoreRule {
  const rule = CORE_RULES.find((candidate) => candidate.term === term);
  if (rule === undefined) throw new Error(`no core rule for ${term}`);
  return rule;
}

describe("Telugu core-term glossary (frontend-03)", () => {
  for (const rule of CORE_RULES) {
    it(`renders '${rule.term}' with its one farm word`, () => {
      const sources = KEYS.filter((key) => rule.source.test(englishText(key)));
      expect(sources.length, rule.term).toBeGreaterThan(0);
      const problems: string[] = [];
      for (const key of sources) {
        if (rule.exempt?.[key] !== undefined) continue;
        const value = TE[key];
        if (value === undefined) {
          problems.push(`${key}: no Telugu translation`);
        } else if (!rule.canonical.test(value)) {
          problems.push(`${key}: missing ${String(rule.canonical)} — ${value}`);
        }
      }
      expect(problems).toEqual([]);
    });

    it(`keeps the rejected renderings of '${rule.term}' out of every Telugu value and enum label`, () => {
      const problems = TE_ENTRIES.filter(([, value]) => rule.banned.test(value)).map(
        ([key, value]) => `${key}: ${value}`,
      );
      for (const line of TE_ENUM_SOURCE.split("\n")) {
        if (rule.banned.test(line)) problems.push(`enum-labels.ts: ${line.trim()}`);
      }
      expect(problems).toEqual([]);
    });
  }

  it("scans the Telugu enum maps themselves, never an empty slice (te-fu-02)", () => {
    // A renamed TE_LABELS or EnumKind would make indexOf -1 and the slice
    // empty, and every enum-label scan above would pass on nothing.
    expect(TE_ENUM_START).toBeGreaterThanOrEqual(0);
    expect(TE_ENUM_END).toBeGreaterThanOrEqual(0);
    expect(TE_ENUM_SOURCE.length).toBeGreaterThan(1000);
    expect(TE_ENUM_SOURCE).toContain(`DEWORMING: "${deworm.word}"`);
  });

  it("keeps every exemption live: each exempt key still names its term in English", () => {
    for (const rule of CORE_RULES) {
      for (const key of Object.keys(rule.exempt ?? {}) as MessageKey[]) {
        expect(rule.source.test(englishText(key)), `${rule.term}: ${key}`).toBe(true);
      }
    }
  });

  it("writes the pen only in the forms te-glossary.ts lists, so a swap is search-and-replace", () => {
    // The stem every form shares (దొడ్ for దొడ్డి / దొడ్లు).
    let stem = PEN_FORMS[0]!;
    for (const form of PEN_FORMS) {
      while (!form.startsWith(stem)) stem = stem.slice(0, -1);
    }
    expect(stem.length).toBeGreaterThan(1);
    const word = new RegExp(`${escapeRegExp(stem)}[\\u0C00-\\u0C7F]*`, "gu");
    const strays: string[] = [];
    for (const [key, value] of TE_ENTRIES) {
      for (const match of value.matchAll(word)) {
        if (!PEN_FORMS.includes(match[0])) strays.push(`${key}: ${match[0]}`);
      }
    }
    expect(strays).toEqual([]);
  });

  it("names the pen and the herd the same way in the nav, the page titles and the enum labels", () => {
    expect(TE["nav.buckets"]).toBe(TE_PEN.many);
    expect(TE["buckets.title"]).toBe(TE_PEN.many);
    expect(TE["doc.title.buckets"]).toBe(TE_PEN.many);
    expect(TE["animals.filter.allBuckets"]).toBe(`అన్ని ${TE_PEN.many}`);
    expect(TE["animalDetail.actions.moveBucket"]).toBe(`${TE_PEN.one} మార్చండి`);
    expect(TE["health.form.scopeBucket"]).toBe(`మొత్తం ${TE_PEN.one}`);
    expect(enumLabel("taskCategory", "BUCKET_MOVE", "te")).toBe(`${TE_PEN.one} మార్పు`);
    expect(TE["nav.group.herd"]).toBe(herd.word);
    expect(TE["animals.list.title"]).toBe(herd.word);
    expect(TE["dashboard.buckets.title"]).toBe(`${TE_PEN.ofMany} వారీ ${herd.word}`);
  });

  it("says heat, withdrawal, duty and dip in the farm words on the screens that act on them", () => {
    expect(enumLabel("taskCategory", "HEAT_WATCH", "te")).toBe(`${heat.word} గమనింపు`);
    expect(TE["taskGen.return_to_heat_watch"]).toContain(`మళ్లీ ${heat.word}కు`);
    expect(TE["health.form.withdrawalLabel"]).toBe(`${withdrawal.word} ముగిసే తేదీ`);
    expect(TE["animalDetail.healthEvents.traceWithdrawal"]).toBe(`${withdrawal.word} {date} వరకు`);
    expect(TE["worker.title"]).toBe(`నా ${duty.many}`);
    expect(TE["worker.empty.title"]).toBe(`ప్రస్తుతం ${duty.many} లేవు`);
    expect(TE["health.form.linkedDutyLabel"]).toBe(`సంబంధిత ${duty.word}`);
    expect(TE["kidding.dialog.navelLabel"]).toContain(`బొడ్డు తాడును 7% అయోడిన్‌లో ${dip.word}`);
  });
});

describe("the deworming word and the frontend-03 riders (te-fu-02)", () => {
  const rule = coreRule("deworm");

  it("bans పురుగుల మందు (insecticide) but not the glossary's own నులిపురుగుల మందు", () => {
    expect(deworm.word).toBe("నులిపురుగుల మందు");
    for (const word of [deworm.word, `${deworm.word}లు`, `${deworm.word} రౌండ్`, "పురుగుల పరీక్ష"]) {
      expect(rule.banned.test(word), word).toBe(false);
    }
    for (const word of deworm.rejected) expect(rule.banned.test(word), word).toBe(true);
    expect(rule.banned.test("టీకా లేదా పురుగుల మందు")).toBe(true);
    expect(rule.canonical.test("నులిపురుగు మందులు")).toBe(false);
  });

  it("holds every English mention of deworming, dewormings included, to the rule", () => {
    // quarantine-v2 re-baseline: the day-4 duty's English says 'drench' now
    // (its Telugu keeps the deworming word, pinned below).
    for (const key of [
      "taskGen.deworming_round",
      "taskGen.kid_weaning_parasite_check",
      "animalDetail.healthEvents.emptyDescription",
      "simulation.help.field.costs.vet_per_animal_per_year",
    ] as const) {
      expect(rule.source.test(englishText(key)), key).toBe(true);
    }
  });

  it("labels deworming the same way on the health form, the duty chip and the round panel", () => {
    expect(enumLabel("eventType", "DEWORMING", "te")).toBe(deworm.word);
    expect(enumLabel("taskCategory", "DEWORMING", "te")).toBe(deworm.word);
    // health-08-worm-checks: the round is a worm check now, and its drench
    // (only for the goats and pens the rules pick) is the dewormer.
    expect(TE["taskGen.deworming_round"]).toContain("పురుగుల పరీక్ష");
    expect(TE["taskGen.deworming_round"]).toContain(`నియమాలు ఎంచిన మేకలకు, దొడ్లకు మాత్రమే ${deworm.word}`);
    // quarantine-v2 re-baseline: the day-4 duty is the quarantine drench.
    expect(TE["taskGen.quarantine_deworm"]).toContain(`రోజు 4: క్వారంటైన్ ${deworm.word}`);
    // The worm check stays a check; only the drench is the dewormer.
    expect(TE["taskGen.kid_weaning_parasite_check"]).toContain("పురుగుల పరీక్ష");
    for (const key of [
      "health.page.description",
      "health.log.emptyDescription",
      "animalDetail.healthEvents.emptyDescription",
      "purchases.form.historyHint",
    ] as const) {
      expect(TE[key], key).toContain(`${deworm.word}లు`);
    }
  });

  it("names the Deworming programme in Telugu in the round panel", () => {
    expect(programmeLabel("Deworming", "te")).toBe(deworm.word);
    expect(programmeLabel("Deworming", "en")).toBe("Deworming");
    expect(EN["taskGen.programme.deworming"]).toBe("Deworming");
  });

  it("lists the quarantine schedule's doses by the programme names the duty titles use", () => {
    for (const key of ["health.round.quarantineAddWarning", "health.round.quarantineAddWarningLater"] as const) {
      const value = TE[key]!;
      expect(value, key).toContain(`${deworm.word}, PPR, ${TE["taskGen.programme.et"]} + ధనుర్వాతం`);
      expect(value, key).toContain("చిటుకు రోగం (ET) + ధనుర్వాతం");
      expect(value, key).toContain(TE["taskGen.programme.goat_pox"]);
      expect(value, key).toContain("గాలికుంటు (FMD)");
      expect(value, key).toContain(TE["taskGen.programme.fmd"]);
      // No bare acronym is left in the list.
      expect(value, key).not.toMatch(/, FMD|PPR, ET/);
    }
  });

  it("matches the writing pen only as a word of its own", () => {
    const pen = coreRule("pen (bucket)").banned;
    for (const word of ["ఓపెన్ చేయండి", "పెన్సిలిన్ ఇంజెక్షన్", "పెన్షన్"]) {
      expect(pen.test(word), word).toBe(false);
    }
    for (const word of ["పెన్ మార్చండి", "(పెన్)", "పెన్‌లో", "పెన్ను", "పెంట", "బకెట్"]) {
      expect(pen.test(word), word).toBe(true);
    }
  });

  it("sends the walkthrough to each pen, never 'to the toilet'", () => {
    expect(TE["screening.check.description"]).toMatch(
      new RegExp(`^ఒక్కో ${TE_PEN.one} దగ్గరికి వెళ్లండి: `, "u"),
    );
    expect(TE["screening.check.description"]).not.toContain(`ఒక్కో ${TE_PEN.to}`);
  });

  it("asks whether the navel was dipped, over the yes / no choice", () => {
    const label = TE["kidding.dialog.navelLabel"]!;
    expect(label).toBe("{young} {index} బొడ్డు తాడును 7% అయోడిన్‌లో ముంచారా?");
    expect(label).toContain(dip.word);
    expect(label.endsWith("?")).toBe(true);
  });

  it("names the recovery pen by its own label in the workflow-pen refusal", () => {
    const recovery = enumLabel("bucket", "RECOVERY", "te");
    expect(TE["animals.validation.workflowBuckets"]).toMatch(
      new RegExp(`^గర్భం, ప్రసూతి మరియు ${recovery} ${TE_PEN.toMany} `, "u"),
    );
    expect(TE["animals.validation.workflowBuckets"]).not.toContain("రికవరీ");
  });

  it("calls the finance page ఆర్థికం while it loads, fails and retries", () => {
    const title = TE["finance.title"]!;
    expect(title).toBe("ఆర్థికం");
    expect(TE["finance.loading"]).toBe(`${title} లోడ్ అవుతోంది…`);
    expect(TE["finance.loadFailed"]).toBe(`${title} లోడ్ కాలేదు.`);
    expect(TE["finance.retry"]).toBe(`${title} మళ్లీ ప్రయత్నించు`);
    const stray = TE_ENTRIES.filter(([key, value]) => key.startsWith("finance.") && value.includes("ఫైనాన్స్"));
    expect(stray).toEqual([]);
  });

  it("keeps the festival price and the Bakrid clause in the festival-hold help, with no herd exemption", () => {
    const key = "simulation.help.field.sales.festival_hold_months";
    expect(EN[key]).toContain("at the festival price");
    expect(EN[key]).toContain("Bakrid");
    expect(TE[key]).toContain("పండుగ ధరకు");
    expect(TE[key]).toContain("బక్రీద్");
    expect(TE[key]).toMatch(new RegExp(`${herd.word}${NO_SIGN_AFTER}`, "u"));
    expect(coreRule("herd").exempt?.[key]).toBeUndefined();
  });
});

describe("the weaning and deworming patterns (te-fu-03)", () => {
  const wean = TERM_RULES.find((rule) => rule.term === "wean")!;
  const dewormRule = coreRule("deworm");

  it("holds weaning to its own forms, so 'suspicion' (అనుమానం) cannot pass for it", () => {
    expect(wean.canonical).toBeInstanceOf(RegExp);
    for (const word of [
      "పాలు మాన్పించండి",
      "పాలు మాన్పించడం",
      "పాలు మాన్పించే రోజు",
      "పాలు మానిన పిల్ల",
      "పాలు మానే వయసు",
      "పాలు మానక ముందు",
    ]) {
      expect(contains(word, wean.canonical), word).toBe(true);
    }
    // The bare stem మాన is inside అనుమానం: a weaning string that only said
    // 'the kids' suspicion' passed the old rule.
    for (const word of ["పిల్లల అనుమానం", "పొదుగు వాపు (మాస్టైటిస్) అనుమానం"]) {
      expect(word, word).toContain("మాన");
      expect(contains(word, wean.canonical), word).toBe(false);
    }
  });

  it("bans the insecticide word in every spacing, with or without the plural, and nothing else", () => {
    for (const word of ["పురుగుమందుల ఖర్చు", "పురుగు మందు", "పురుగుల మందు", "పురుగులమందు", "టీకా లేదా పురుగుమందు"]) {
      expect(dewormRule.banned.test(word), word).toBe(true);
    }
    for (const word of [deworm.word, `${deworm.word}లు`, `${deworm.word}ల ఖర్చు`, "పురుగుల పరీక్ష"]) {
      expect(dewormRule.banned.test(word), word).toBe(false);
    }
    expect(deworm.rejected).toEqual(
      expect.arrayContaining(["పురుగుల మందు", "పురుగు మందు", "పురుగుమందు", "పురుగులమందు"]),
    );
    for (const word of deworm.rejected) expect(dewormRule.banned.test(word), word).toBe(true);
  });

  it("states the deworming word in te.ts's header comment", () => {
    const source = readFileSync(join(import.meta.dirname, "te.ts"), "utf8");
    // The comment's lines joined, without their leading ' * '.
    const header = source.slice(0, source.indexOf("*/")).replace(/\s*\n\s*\*\s*/g, " ");
    expect(header).toContain(
      `deworming ${deworm.word} (provisional until the crew word test; never పురుగుల మందు, insecticide)`,
    );
  });
});

describe("ఫారం means the farm, never a form (frontend-03)", () => {
  const FARM_WORD = /ఫార[ంమ]/u;

  it("uses no ఫారం in any Telugu value whose English is about a form", () => {
    const sources = KEYS.filter((key) => /\bforms?\b/i.test(EN[key]));
    expect(sources.length).toBeGreaterThan(0);
    const problems = sources
      .filter((key) => TE[key] !== undefined && FARM_WORD.test(TE[key]))
      .map((key) => `${key}: ${TE[key]}`);
    expect(problems).toEqual([]);
  });

  it("gives 'Open form' an action that cannot be read as 'Open farm'", () => {
    const { recordDetails, farm } = TE_CORE_TERMS;
    expect(TE["worker.openForm"]).toBe(recordDetails.word);
    expect(TE["tasks.openForm"]).toBe(recordDetails.word);
    expect(TE["owner.overview.open"]).toContain(farm.word);
    expect(TE["worker.openForm"]).not.toBe(TE["owner.overview.open"]);
  });

  it("spells the farm one way in the singular (ఫారం, not ఫారమ్)", () => {
    // The written plurals ఫారమ్‌లు and ఫారమ్‌లను (ZWNJ, then ల) stay.
    const problems = TE_ENTRIES.filter(([, value]) => /ఫారమ్(?!\u200Cల)/u.test(value)).map(
      ([key, value]) => `${key}: ${value}`,
    );
    expect(problems).toEqual([]);
  });
});
