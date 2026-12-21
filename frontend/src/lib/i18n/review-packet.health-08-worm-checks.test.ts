/**
 * health-08-worm-checks, verification round 1 repair: the native-review packet
 * carries every Telugu string the repair added or changed (the FAMACHA titles'
 * nose rule and the does' pens' levamisole ban, the worm check's scoring from
 * 1 month, the external-parasite check's label cautions, the worm-check
 * guide's scores, drugs, June-October, young-kid, scours, nose and Bakrid-lot
 * lines, and the round panel's worm-check notes), each flagged with what the
 * reviewer must check, its watch words still in the Telugu. Round 2: the
 * June-October strings that send the crew to the quarantine pen carry the
 * batch's arrival-duty rule (that pen last, with its own boots and tools).
 * review-packet.test.ts checks the whole committed file.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en from "./en";
import {
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  REVIEW_PACKET_PATH,
  buildTeluguReviewPacket,
  reviewSections,
} from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<string, string>>>;
const EN = en as Readonly<Record<string, string>>;
const MARKER = "New in health-08-worm-checks";

const NOSE = "ముక్కు కారుతూ జ్వరం ఉంటే: ఆ మేకను వెంటనే విడదీసి, యజమానికి చెప్పండి";
/** Round 2: the quarantine pen last, with its own boots and tools (the batch's
 *  arrival duty), wherever a June-October check sends the crew there. */
const QUARANTINE_PEN_LAST =
  "మిగతా దొడ్లు అన్నీ అయ్యాక చివర్లో, ఆ దొడ్డి కోసమే ఉంచిన వేరు బూట్లు, పనిముట్లతో";

/** Each new or changed string's flag: [key, the Telugu it still says]. */
const FLAGS: readonly (readonly [string, string])[] = [
  ["taskGen.famacha_round", NOSE],
  ["taskGen.famacha_wet_season_round", NOSE],
  ["taskGen.famacha_doe_pens_round", NOSE],
  ["taskGen.famacha_doe_pens_round", "ఈతకు దగ్గరలో ఉన్న తల్లులకు లెవామిసోల్ వద్దు"],
  ["taskGen.deworming_round", "1 నెల నిండిన ప్రతి మేకకు"],
  ["taskGen.ectoparasite_check_round", "చలి ఎక్కువ లేని"],
  ["taskGen.ectoparasite_check_round", "దాహంతో ఉన్న"],
  ["health.wormCheck.drugs", "2 నెలలు నిండిన మేకలు:"],
  ["health.wormCheck.scores", "2 నెలలు నిండిన మేకలకే"],
  ["health.wormCheck.youngKid", "ఒక్కదానికే"],
  ["health.wormCheck.wetSeason", "రెండు వారాల ఫామాచా"],
  ["health.wormCheck.wetSeason", "క్వారంటైన్‌లో ఉన్న మేకకు"],
  ["health.wormCheck.scours", "కాక్సిడియోసిస్ మందు"],
  ["health.wormCheck.nose", "PPR కావచ్చు"],
  ["health.wormCheck.bakridLot", "మామూలు స్కోరింగ్"],
  ["health.wormCheck.bakridLot", "తర్వాత ఒక వారం వరకు"],
  ["health.wormCheck.bakridLot", "యజమాని చెబితేనే క్లోసాంటెల్"],
  ["health.round.youngStockNoteWetCheck", "ఈ పరీక్షే వాటికీ"],
  ["health.round.youngStockNoteWetCheckOne", "ఈ పరీక్షే దానికీ"],
  ["health.round.quarantineNoteWormCheck", "లెక్కలోకి రాదు"],
  ["health.round.quarantineNoteWormCheckOne", "లెక్కలోకి రాదు"],
  ["health.round.quarantineNoteWetCheck", "వెంటనే యజమానికి చెప్పండి"],
  ["health.round.quarantineNoteWetCheckOne", "వెంటనే యజమానికి చెప్పండి"],
  ["health.wormCheck.wetSeason", QUARANTINE_PEN_LAST],
  ["health.round.quarantineNoteWetCheck", QUARANTINE_PEN_LAST],
  ["health.round.quarantineNoteWetCheckOne", QUARANTINE_PEN_LAST],
  ["health.round.youngStockNoteWetCheck", QUARANTINE_PEN_LAST],
  ["health.round.youngStockNoteWetCheckOne", QUARANTINE_PEN_LAST],
];

/** The 18 strings the repair added or changed in Telugu. */
const CHANGED = [...new Set(FLAGS.map(([key]) => key))];
const GUIDE_LINES = [
  "health.wormCheck.wetSeason",
  "health.wormCheck.youngKid",
  "health.wormCheck.nose",
  "health.wormCheck.bakridLot",
  "health.wormCheck.scours",
];
const ROUND_NOTES = [
  "health.round.youngStockNoteWetCheck",
  "health.round.youngStockNoteWetCheckOne",
  "health.round.quarantineNoteWormCheck",
  "health.round.quarantineNoteWormCheckOne",
  "health.round.quarantineNoteWetCheck",
  "health.round.quarantineNoteWetCheckOne",
];

describe("the health-08-worm-checks repair rows of the packet", () => {
  it("covers all 18 new or changed Telugu strings", () => {
    expect(CHANGED).toHaveLength(18);
    const rows = new Set(reviewSections().flatMap((section) => section.rows.map((row) => row.key)));
    for (const key of CHANGED) {
      expect(rows.has(key), key).toBe(true);
      expect(TE[key], key).toBeTruthy();
      expect(TE[key], key).not.toBe(EN[key]);
    }
  });

  it("enters the guide's new lines right after its close line, once each", () => {
    const close = NATIVE_REVIEW_EXTRA_KEYS.indexOf("health.wormCheck.close");
    expect(close).toBeGreaterThan(-1);
    expect(NATIVE_REVIEW_EXTRA_KEYS.slice(close + 1, close + 1 + GUIDE_LINES.length)).toEqual(GUIDE_LINES);
    for (const key of [...GUIDE_LINES, "health.wormCheck.scores", "health.wormCheck.drugs"]) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
    }
  });

  it("lists the round panel's worm-check notes under Herd rounds", () => {
    const herdRounds = reviewSections().find((section) => section.title === "Herd rounds");
    expect(herdRounds).toBeDefined();
    const keys = herdRounds!.rows.map((row) => row.key);
    for (const key of ROUND_NOTES) expect(keys, key).toContain(key);
  });

  it("flags each one with what to check, its watch words still in the Telugu", () => {
    for (const [key, watch] of FLAGS) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.watch === watch && flag.note.includes(MARKER),
      );
      expect(flags, `${key}: ${watch}`).toHaveLength(1);
      expect(TE[key], `${key}: ${watch}`).toContain(watch);
    }
  });

  it("keeps every earlier flag's watch words live", () => {
    const stale = NATIVE_REVIEW_FLAGS.filter(
      (flag) => flag.watch !== undefined && flag.key in EN && !(TE[flag.key] ?? "").includes(flag.watch),
    ).map((flag) => `${flag.key}: ${flag.watch}`);
    expect(stale).toEqual([]);
  });

  it("keeps the placeholders", () => {
    const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((match) => match[1]).sort();
    for (const key of CHANGED) expect(placeholders(TE[key] ?? ""), key).toEqual(placeholders(EN[key] ?? ""));
  });

  it("is in the committed packet, the fresh build", () => {
    const packet = readFileSync(join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH), "utf8");
    expect(packet).toBe(buildTeluguReviewPacket());
    for (const key of CHANGED) expect(packet, key).toContain(`| \`${key}\` |`);
  });
});
