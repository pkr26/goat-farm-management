/**
 * herd-vaccines-01-cadence (pa-23 part 1): a seeded programme's timing note in
 * the worker's language.
 *
 * The server sends each vaccine template's `timing_note` in English (backend
 * seed.py VACCINE_TEMPLATES; an installed farm's notes follow by migration,
 * unless the owner edited one). The catalog holds each seeded note as
 * `health.programmeNote.<slug>`, the English byte for byte the server's, with
 * its Telugu. A Telugu session shows the Telugu only while the server's note
 * is exactly the catalog's English and that English is still the text the
 * Telugu was translated from (PROGRAMME_NOTE_TRANSLATED_FROM): a note the
 * owner edited, or one a release changed before the catalog followed, shows
 * as the server sent it, never a stale translation. programme-notes.test.ts
 * fails when the catalog's English and the recorded source part.
 */

import en, { type MessageKey } from "@/lib/i18n/en";
import { translate, type Language } from "@/lib/i18n";

/** Seeded template name → its note's catalog key. */
export const PROGRAMME_NOTE_KEYS: Readonly<Record<string, MessageKey>> = {
  FMD: "health.programmeNote.fmd",
  PPR: "health.programmeNote.ppr",
  "Enterotoxaemia (ET)": "health.programmeNote.enterotoxaemia_et",
  "Haemorrhagic Septicaemia (HS)": "health.programmeNote.haemorrhagic_septicaemia_hs",
  "Goat Pox": "health.programmeNote.goat_pox",
  "Black Quarter": "health.programmeNote.black_quarter",
  "Johne's Disease": "health.programmeNote.johne_s_disease",
  Anthrax: "health.programmeNote.anthrax",
  CCPP: "health.programmeNote.ccpp",
  "Tetanus (TT)": "health.programmeNote.tetanus_tt",
  "ET + TT pre-kidding": "health.programmeNote.et_tt_pre_kidding",
  Deworming: "health.programmeNote.deworming",
  "Anti-coccidial drench": "health.programmeNote.anti_coccidial_drench",
};

/** The English each Telugu note was translated from. Change a note's English
 * and its Telugu together, then this copy: until then the server's English
 * shows (programmeNote). */
export const PROGRAMME_NOTE_TRANSLATED_FROM: Readonly<Record<string, string>> = {
  FMD: "Kids at 4 months with PPR and Goat Pox, booster 4 weeks later; then every 6 months (1 March, 1 September). 1 ml deep into the neck muscle; goat vaccine kept at 2–8 °C, never frozen; a new needle for every goat.",
  PPR: "Live vaccine. Kids at 4 months with Goat Pox (other side of the neck); again at 7 months if the first was under 6 months, never June-September. Adults every 3 years. 1 ml under the skin; mix with its chilled diluent on site, keep on ice, use within 1 hour; a new needle for every goat. Record every camp dose.",
  "Enterotoxaemia (ET)":
    "Kids at 2 months, booster 4 weeks later (kids of a doe with no ET before kidding: first week, 4 weeks later, again at 2 months). Meat males 3 months on, then every 4; females in the kid and foundation pens every 4. Herd round in May. 2 ml under the skin of the neck, from the ET + TT vial; a new needle for every goat.",
  "Haemorrhagic Septicaemia (HS)":
    "Conditional, off unless enabled: cattle, buffalo or sheep-flock contact; the farm's village on the AHD's HS list, or the AHD vaccinating goats against HS there; HS (P. multocida type B or E) lab-confirmed in goats or sheep in Nizamabad, Nirmal, Jagtial, Kamareddy or Nanded, or found at a post-mortem on the farm. Then 4 months, booster 4 weeks, yearly in May; a new needle for every goat.",
  "Goat Pox":
    "Live vaccine (Uttarkashi strain). Kids at 4 months with PPR (other side of neck); again at 7 months if first dosed under 6 months, never June-September. Adults every 3 years. 1 ml under the skin; mix with its chilled diluent on site, keep on ice, use within 1 hour; a new needle for every goat. Never to a doe that may be in kid.",
  "Black Quarter":
    "Advisory only: a cattle and sheep disease, seldom of goats. Not given on this farm.",
  "Johne's Disease": "Advisory only: screened for and culled, not vaccinated.",
  Anthrax:
    "Conditional: only when the AHD vaccinates the village or mandal, or anthrax is confirmed within 5 km. AHD or vet only; 0.5 ml under the skin of the tail; never to a pregnant doe or within 3 weeks of slaughter; no antibiotics 7–10 days either side; a new needle for every goat.",
  CCPP: "Conditional: only once a lab (PCR) confirms the CCPP germ nearby and a licensed vaccine matching it is sold. No CCPP vaccine is licensed in India.",
  "Tetanus (TT)":
    "Triggered: after a deep wound, surgery or a hard kidding, when the last tetanus dose (ET + TT counts) is over 6 months old. A new needle for every goat.",
  "ET + TT pre-kidding":
    "4–6 weeks before kidding; two doses 15 days apart; each pregnancy; a new needle for every goat",
  Deworming:
    "By test, not by calendar: drench only the goats an eyelid (FAMACHA) or dung check picks out, from 2 months of age. No albendazole for females 6 months or older: give fenbendazole with closantel or levamisole.",
  "Anti-coccidial drench":
    "Not a calendar dose: a kid 3 weeks–6 months with watery or bloody scours, or its pen once a case is confirmed. Toltrazuril 20 mg/kg once (up to 6 weeks and 20 kg), else amprolium 50 mg/kg daily for 5 days.",
};

/** The timing note of programme ``name`` as the server sent it (``note``),
 * in ``language``: the catalog's Telugu for an unedited seeded note, else the
 * note unchanged. null for an empty note. */
export function programmeNote(
  name: string | null | undefined,
  note: string | null | undefined,
  language: Language,
): string | null {
  if (!note || !note.trim()) return null;
  if (language === "en" || !name || !Object.hasOwn(PROGRAMME_NOTE_KEYS, name)) return note;
  const key = PROGRAMME_NOTE_KEYS[name];
  if (note !== en[key] || en[key] !== PROGRAMME_NOTE_TRANSLATED_FROM[name]) return note;
  return translate(language, key);
}
