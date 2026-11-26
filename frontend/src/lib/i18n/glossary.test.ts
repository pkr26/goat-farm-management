/**
 * Telugu livestock glossary (frontend-01): the husbandry words a worker acts
 * on use one canonical farm word everywhere, and the known mistranslations
 * (udder as sorghum, bedding as crowbar, feed bunks as clumps, …) can never
 * come back. Each rule keys on the English source text, so a new string that
 * mentions the term is held to the same word.
 *
 * Not covered here: the core-term glossary for pen, herd, heat, withdrawal
 * and duty (frontend-03).
 */

import { describe, expect, it } from "vitest";

import { enumLabel } from "@/lib/enum-labels";

import en, { type MessageKey } from "./en";
import te from "./te";

const EN = en as Readonly<Record<MessageKey, string>>;
const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const KEYS = Object.keys(EN) as MessageKey[];
const TE_ENTRIES = Object.entries(TE) as [MessageKey, string][];

interface TermRule {
  /** The English term, for failure messages. */
  term: string;
  /** Matches an English value that mentions the term. */
  source: RegExp;
  /** The canonical Telugu word (or stem) the translation must contain. */
  canonical: string;
  /** Renderings that mean something else and must never reappear. */
  banned: readonly (string | RegExp)[];
}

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
  // 'పాలు తొలగించండి' reads as 'remove the milk'; weaning is పాలు మాన్పించడం.
  { term: "wean", source: /\bwean(s|ed|ing)?\b/i, canonical: "", banned: ["పాలు తొలగి"] },
  // Hoof is గిట్ట (plural గిట్టలు); గిట్టు is a misspelling.
  { term: "hoof", source: /\bhoo(f|ves)\b/i, canonical: "గిట్ట", banned: ["గిట్టు"] },
  // The quarantine 'zero grain' rule: దృఢమేత ('firm feed') is not a farm word.
  {
    term: "zero grain",
    source: /\bzero grain\b/i,
    canonical: "దాణా",
    banned: ["దృఢమేత"],
  },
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
        if (rule.canonical !== "" && !value.includes(rule.canonical)) {
          problems.push(`${key}: missing ${rule.canonical} — ${value}`);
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
    // The subcutaneous quarantine doses say so in words a worker reads.
    for (const key of [
      "taskGen.quarantine_deworm",
      "taskGen.quarantine_ppr_vaccine",
      "taskGen.quarantine_et_tetanus_vaccine",
      "taskGen.quarantine_goat_pox_vaccine",
      "taskGen.quarantine_fmd_vaccine",
    ] as const) {
      expect(TE[key], key).toContain("చర్మం కింద");
    }
  });

  it("names the fecal-exam record by the health form's own event-type label", () => {
    expect(TE["taskGen.quarantine_fecal_exam"]).toContain(enumLabel("eventType", "FECAL_EXAM", "te"));
    expect(EN["taskGen.quarantine_fecal_exam"]).toContain(enumLabel("eventType", "FECAL_EXAM", "en"));
    expect(EN["taskGen.quarantine_fecal_exam"]).not.toContain("FECAL_EXAM");
  });

  it("spells out the corrected shed, tablet-setup and quarantine instructions", () => {
    expect(TE["taskGen.shed_disinfection_round"]).toBe(
      "షెడ్ క్రిమిసంహారక రౌండ్ — క్రిమిసంహారక మందు + సున్నం; ప్రసూతి గదులపై ప్రత్యేక శ్రద్ధ",
    );
    expect(TE["worker.setup.title"]).toBe("ఈ టాబ్లెట్‌ను సెటప్ చేయండి");
    expect(TE["taskGen.quarantine_rest"]).toContain(
      "ఎండు మేత మాత్రమే — దాణా/ధాన్యం అస్సలు పెట్టకండి",
    );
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
