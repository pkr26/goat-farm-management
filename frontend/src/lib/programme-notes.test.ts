/**
 * herd-vaccines-01-cadence (HV-F04, HV-F08): a seeded programme's timing note
 * in the worker's language. The Telugu shows only for the server's exact
 * English note while that English is the text the Telugu was translated from;
 * an edited or changed note, an unknown programme or an empty note shows as
 * sent (or not at all).
 */

import { afterEach, describe, expect, it, vi } from "vitest";

import { installLanguageCatalog } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";

import * as notes from "./programme-notes";
import { PROGRAMME_NOTE_KEYS, PROGRAMME_NOTE_TRANSLATED_FROM, programmeNote } from "./programme-notes";

installLanguageCatalog("te", te);

afterEach(() => {
  vi.restoreAllMocks();
});

describe("programmeNote", () => {
  it("records, for every seeded programme, the English its Telugu was translated from", () => {
    expect(Object.keys(PROGRAMME_NOTE_TRANSLATED_FROM).sort()).toEqual(Object.keys(PROGRAMME_NOTE_KEYS).sort());
    for (const [name, key] of Object.entries(PROGRAMME_NOTE_KEYS)) {
      // Change a note's English without its Telugu and this fails.
      expect(en[key], name).toBe(PROGRAMME_NOTE_TRANSLATED_FROM[name]);
      expect(te[key], name).toBeTruthy();
      expect(te[key], name).not.toBe(en[key]);
    }
  });

  it("gives the Telugu for the server's exact note and the note as sent otherwise", () => {
    const ppr = en["health.programmeNote.ppr"];
    expect(programmeNote("PPR", ppr, "te")).toBe(te["health.programmeNote.ppr"]);
    expect(programmeNote("PPR", ppr, "en")).toBe(ppr);
    expect(programmeNote("PPR", "Our vet's own PPR note", "te")).toBe("Our vet's own PPR note");
    expect(programmeNote("Rabies", "A new vaccine", "te")).toBe("A new vaccine");
    expect(programmeNote("PPR", "", "te")).toBeNull();
    expect(programmeNote("PPR", null, "te")).toBeNull();
    expect(programmeNote(null, ppr, "te")).toBe(ppr);
  });

  it("falls back to the server's English when the Telugu's source no longer matches", () => {
    const sources = notes.PROGRAMME_NOTE_TRANSLATED_FROM as Record<string, string>;
    const saved = sources.PPR!;
    try {
      sources.PPR = "an older English note";
      const ppr = en["health.programmeNote.ppr"];
      expect(programmeNote("PPR", ppr, "te")).toBe(ppr);
    } finally {
      sources.PPR = saved;
    }
  });

  it("carries the needle rule in both languages on every vaccine the crew gives", () => {
    for (const name of ["FMD", "PPR", "Enterotoxaemia (ET)", "Goat Pox", "Haemorrhagic Septicaemia (HS)",
      "Anthrax", "Tetanus (TT)", "ET + TT pre-kidding"]) {
      const key = PROGRAMME_NOTE_KEYS[name]!;
      expect(en[key].toLowerCase(), name).toContain("a new needle for every goat");
      expect(te[key], name).toContain("ప్రతి మేకకు కొత్త సూది");
    }
    expect(en["health.programmeNote.enterotoxaemia_et"]).toContain(
      "2 ml under the skin of the neck, from the ET + TT vial",
    );
  });
});

describe("the skip dialog's line on a farm's first round (herd-vaccines-01-cadence)", () => {
  it("says a skipped first round is put off, never ended", async () => {
    const { vaccineSkipHintKey } = await import("@/lib/vaccine-deferrals");
    const herd = { category: "VACCINE", animal_id: null, purchase_batch_id: null };
    expect(vaccineSkipHintKey({ ...herd, title_key: "ppr_first_round" })).toBe("tasks.skip.firstRoundHint");
    expect(vaccineSkipHintKey({ ...herd, title_key: "goat_pox_first_round" })).toBe("tasks.skip.firstRoundHint");
    expect(vaccineSkipHintKey({ ...herd, title_key: "ppr_vaccination_round" })).toBe("tasks.skip.vaccineRoundHint");
    expect(en["tasks.skip.firstRoundHint"]).toContain("the next 1st or 15th lists its goats again");
  });

  // herd-vaccines-01-cadence verification round 1 (HV-R1-F1): the skip puts
  // the round off, a goat added by hand too, but a person's decision about
  // one goat outlives it, in both languages.
  it("says a goat left out as 'Not eligible' or 'No dose owed' stays off the first rounds", () => {
    const hint = en["tasks.skip.firstRoundHint"];
    expect(hint).toContain("a goat added by hand too");
    expect(hint).toContain("the 15th in February, June, August and October; from 17 November, the 15 December round");
    expect(hint).toContain("A goat left out as 'Not eligible' or 'No dose owed' stays off the first rounds");
    expect(hint).toContain("the 15 December round asks her again");
    // Verification round 2: only remedies the app has. No first round comes
    // for a held goat alone and nobody can make a vaccine round, so the line
    // never sends the owner to a 'later list' that may not come.
    expect(hint).toContain(
      "To dose her sooner, add her by hand to an open first round, or have the vet give the dose on her own record.",
    );
    expect(hint).not.toContain("later list");
    expect(hint).not.toMatch(/declare/i);
    const telugu = te["tasks.skip.firstRoundHint"];
    expect(telugu).toContain("వాయిదా పడుతుంది");
    for (const kind of ["health.round.exclusionKind.NOT_ELIGIBLE", "health.round.exclusionKind.NO_DOSE_OWED"] as const) {
      const label = (te[kind] ?? "").split(" (")[0] ?? "";
      expect(label, kind).not.toBe("");
      expect(telugu).toContain(`'${label}'`);
    }
    expect(telugu).toContain("డిసెంబర్ 15 రౌండ్");
    expect(telugu).toContain("తెరిచి ఉన్న మొదటి రౌండ్‌లో");
    expect(telugu).toContain("ఆమె సొంత నమోదులో");
    expect(telugu).not.toContain("తర్వాతి లిస్టులో");
  });
});
