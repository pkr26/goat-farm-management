/**
 * te-fu-03 independent verification (round 1): the Telugu native-review
 * packet must be accurate before the native-speaker session, because the
 * session reads only what the packet shows.
 *
 * These tests read the committed docs/i18n/telugu-review-packet.md the way
 * the reviewer reads it, and check every fact a te-fu-03 note states (a word
 * count, a quoted Telugu word, a key it names) against the catalogs
 * themselves, so a note cannot send the reviewer after a word that is not on
 * the screen.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { enumCodes, enumLabel, teluguEnumLabel, type EnumKind } from "@/lib/enum-labels";

import en, { type MessageKey } from "./en";
import { interpolate } from "./index";
import {
  NATIVE_REVIEW_ENUM_ROWS,
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  buildTeluguReviewPacket,
  reviewSections,
} from "./review-packet";
import te from "./te";
import { TE_CORE_TERMS } from "./te-glossary";

const EN = en as Readonly<Record<MessageKey, string>>;
const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN_KEYS = new Set<string>(Object.keys(EN));

const REPO = join(import.meta.dirname, "..", "..", "..", "..");
const PACKET_TEXT = readFileSync(join(REPO, "docs", "i18n", "telugu-review-packet.md"), "utf8");

interface ParsedRow {
  key: string;
  en: string;
  te: string;
  flag: string;
  section: string;
}

/** One Markdown table row, split on its unescaped pipes, cells unescaped. */
function parseRow(line: string, section: string): ParsedRow {
  const cells = line.split(/(?<!\\)\|/).slice(1, -1);
  expect(cells.length, line).toBe(4);
  const [key, english, telugu, flag] = cells.map((cell) => cell.trim());
  const unescape = (text: string) => text.replace(/\\(.)/g, "$1");
  return {
    key: key!.replace(/^`|`$/g, ""),
    en: unescape(english!),
    te: unescape(telugu!),
    flag: unescape(flag!),
    section,
  };
}

const ROWS: ParsedRow[] = [];
{
  let section = "";
  for (const line of PACKET_TEXT.split("\n")) {
    if (line.startsWith("## ")) section = line.slice(3);
    if (line.startsWith("| `")) ROWS.push(parseRow(line, section));
  }
}
const ROW = new Map(ROWS.map((row) => [row.key, row]));

function rowOf(key: string): ParsedRow {
  const row = ROW.get(key);
  expect(row, `${key} is not in the committed packet`).toBeDefined();
  return row!;
}

function te_(key: MessageKey): string {
  const value = TE[key];
  expect(value, `${key} has no Telugu`).toBeDefined();
  return value!;
}

/** A catalog value as one table cell (newlines fold to one space). */
function oneLine(text: string): string {
  return text.replace(/\s*\r?\n\s*/g, " ").trim();
}

/** The keys whose packet rows te-fu-03 added or flagged. */
const TE_FU_03_KEYS = [
  "taskCategory.INSURANCE",
  "taskGen.insurance_renewal",
  "team.notifications.class.kidding_watch",
  "taskGen.kidding_watch",
  "taskGen.kidding_watch_due",
  "taskCategory.KIDDING_WATCH",
  "owner.overview.watch",
  "owner.overview.description",
  "breeding.pregnancy.preview.duties",
  "pagination.showing",
  "kidding.history.paginationLabel",
  "purchases.review.financeEntry",
  "health.round.quarantineAddWarning",
  "health.round.quarantineNote",
  "health.round.quarantineNoteOne",
  "health.round.quarantineNoteClosed",
  "health.round.quarantineNoteClosedOne",
  "purchases.dialog.createAnimalsHint",
  "eventType.DEWORMING",
  "tasks.recurConfirm.verifyNote",
  "tasks.tab.awaiting",
  "tasks.verify",
  "status.ACTIVE",
  "status.CULLED",
  "serverErrors.alreadyTerminal",
  "health.form.nextDueShortWarning",
  "health.form.nextDueShortWarningOne",
  "health.form.nextDueShortWarningRepeat",
  "health.form.nextDueShortWarningRepeatOne",
  "serverErrors.nextDueShortGap",
] as const;

describe("te-fu-03: the committed packet shows each new row as the screen shows it", () => {
  it("lists every te-fu-03 row once, with today's English and Telugu", () => {
    const seen = ROWS.map((row) => row.key);
    expect(seen.length).toBe(new Set(seen).size);
    for (const key of TE_FU_03_KEYS) {
      const row = rowOf(key);
      const dot = key.indexOf(".");
      const kind = key.slice(0, dot);
      const code = key.slice(dot + 1);
      if (EN_KEYS.has(key)) {
        expect(row.en, key).toBe(oneLine(EN[key as MessageKey]));
        expect(row.te, key).toBe(oneLine(te_(key as MessageKey)));
      } else {
        expect(enumCodes(kind as EnumKind), key).toContain(code);
        expect(row.en, key).toBe(enumLabel(kind as EnumKind, code, "en"));
        expect(row.te, key).toBe(teluguEnumLabel(kind as EnumKind, code));
      }
      expect(row.flag, `${key} carries no flag`).not.toBe("");
    }
  });

  it("puts every animal status and the deworming record type in a numbered section before Other keys", () => {
    const headings = PACKET_TEXT.split("\n").filter((line) => /^## \d+\. /.test(line));
    const numbers = headings.map((line) => Number(/^## (\d+)\./.exec(line)![1]));
    // Numbered 1..n with no gap or repeat after the new section went in.
    expect(numbers).toEqual(numbers.map((_, index) => index + 1));
    const statusHeading = headings.find((line) => line.includes("Animal status"));
    expect(statusHeading).toBeDefined();
    expect(headings.at(-1)).toMatch(/Other keys$/);
    expect(headings.indexOf(statusHeading!)).toBe(headings.length - 2);

    const sectionName = statusHeading!.slice(3);
    const inSection = ROWS.filter((row) => row.section === sectionName).map((row) => row.key);
    expect(inSection).toEqual([
      ...enumCodes("status").map((code) => `status.${code}`),
      "eventType.DEWORMING",
    ]);
    // ACTIVE, SOLD, DEAD, CULLED, INACTIVE: no status shows English to a Telugu reader.
    expect(enumCodes("status")).toEqual(["ACTIVE", "SOLD", "DEAD", "CULLED", "INACTIVE"]);
    for (const key of inSection) expect(rowOf(key).te, key).not.toBe("—");
    // The source list is the one the module exports.
    expect(NATIVE_REVIEW_ENUM_ROWS.map((entry) => entry.kind)).toEqual(["status", "eventType"]);
  });

  it("states its row and flag counts truthfully", () => {
    const flagged = ROWS.filter((row) => row.flag !== "").length;
    expect(PACKET_TEXT).toContain(`\n${ROWS.length} rows, ${flagged} flagged.\n`);
    const sectionRows = reviewSections().flatMap((section) => section.rows);
    expect(sectionRows.length).toBe(ROWS.length);
  });

  it("points no flag at a section by a number the new section shifted", () => {
    const stale = ROWS.filter((row) => /\bsection \d+\b/i.test(row.flag)).map(
      (row) => `${row.key}: ${row.flag}`,
    );
    expect(stale).toEqual([]);
    const fresh = buildTeluguReviewPacket();
    expect(fresh).toBe(PACKET_TEXT);
  });

  it("appends the SMS kidding-watch class, the range line and the purchase finance line to the extra keys", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.slice(NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch"));
    expect(tail).toEqual([
      "team.notifications.class.kidding_watch",
      "pagination.showing",
      "purchases.review.financeEntry",
      "tasks.tab.awaiting",
      "tasks.verify",
    ]);
    const others = ROWS.filter((row) => /Other keys$/.test(row.section)).map((row) => row.key);
    for (const key of tail) expect(others, key).toContain(key);
  });
});

describe("te-fu-03: every fact a note states is true of the catalogs", () => {
  it("counts the two insurance spellings as the catalogs hold them", () => {
    const values = Object.values(TE).filter((value): value is string => value !== undefined);
    const withBhima = values.filter((value) => value.includes("భీమా")).length;
    const withBima = values.filter((value) => value.includes("బీమా")).length;
    // The spec's 'about 23' and 'about 7'.
    expect(withBhima).toBeGreaterThanOrEqual(18);
    expect(withBhima).toBeLessThanOrEqual(25);
    expect(withBima).toBe(7);
    const note = rowOf("taskCategory.INSURANCE").flag;
    expect(note).toContain(`${withBhima} catalog values say భీమా`);
    expect(note).toContain(`${withBima} say బీమా`);
    expect(note).toContain("బీమా is the standard spelling");
    expect(note).toContain("frontend-06");
    // 'as this chip does': the chip really is spelled భీమా.
    expect(teluguEnumLabel("taskCategory", "INSURANCE")).toBe("భీమా");
    // The బీమా side named: the simulation and the animal's profit and loss.
    for (const key of ["simulation.token.insurance", "animalDetail.pnl.insurancePremiums"] as const) {
      expect(te_(key), key).toContain("బీమా");
    }
    // The duty title is flagged and still spelled భీమా.
    const renewal = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === "taskGen.insurance_renewal");
    expect(renewal.map((flag) => flag.watch)).toContain("భీమా");
    expect(te_("taskGen.insurance_renewal")).toContain("భీమా");
    expect(rowOf("taskGen.insurance_renewal").flag).toContain("బీమా");
  });

  it("names the kidding watch's four Telugu names as each screen says them", () => {
    const sms = te_("team.notifications.class.kidding_watch");
    expect(sms).toBe("పిల్లల పుట్టుక నిఘా");
    const heading = te_("taskGen.kidding_watch").split(":")[0]!;
    expect(te_("taskGen.kidding_watch_due").split(":")[0]).toBe(heading);
    const chip = teluguEnumLabel("taskCategory", "KIDDING_WATCH")!;
    const owner = te_("owner.overview.watch");
    expect(te_("owner.overview.description")).toContain(owner);
    // Every row of the family names all four, so the reviewer changes them together.
    for (const key of [
      "taskGen.kidding_watch",
      "taskGen.kidding_watch_due",
      "taskCategory.KIDDING_WATCH",
      "owner.overview.watch",
      "owner.overview.description",
      "team.notifications.class.kidding_watch",
    ]) {
      const row = rowOf(key);
      // A row's own Telugu shows its name; the note names the other three.
      for (const name of [heading, chip, owner, sms]) {
        if (!row.te.includes(name)) expect(row.flag, `${key} names ${name}`).toContain(name);
      }
    }
    // The pregnancy preview names the duty by its own heading.
    expect(EN["breeding.pregnancy.preview.duties"]).toContain("kidding watch");
    expect(te_("breeding.pregnancy.preview.duties")).toContain(`, ${heading})`);
    expect(te_("breeding.pregnancy.preview.duties")).not.toContain("ప్రసవ గమనింపు");
    expect(rowOf("breeding.pregnancy.preview.duties").flag).toContain(heading);
    // The SMS row is flagged on its own word, so the flag drops when it is renamed.
    expect(
      NATIVE_REVIEW_FLAGS.some(
        (flag) => flag.key === "team.notifications.class.kidding_watch" && flag.watch === sms,
      ),
    ).toBe(true);
  });

  it("quotes the range line exactly as the kidding history shows it", () => {
    const records = interpolate(te_("kidding.history.paginationLabel"), {
      parturition: te_("kidding.noun.parturition"),
    });
    const line = interpolate(te_("pagination.showing"), { label: records, total: 120, first: 51, last: 100 });
    expect(line).toBe(`${records}: మొత్తం 120, 51–100 చూపుతున్నాం`);
    expect(line).not.toContain("లులో");
    expect(line).not.toContain(`${records}లో`);
    for (const key of ["pagination.showing", "kidding.history.paginationLabel"]) {
      expect(rowOf(key).flag, key).toContain(`'${line}'`);
    }
    expect(rowOf("kidding.history.paginationLabel").flag).toContain(`'${te_("kidding.noun.parturition")}'`);
    expect(rowOf("pagination.showing").flag).toContain("{total} {label}లో {first}–{last} చూపుతున్నాం");
  });

  it("quotes the decision-8 words as the screens hold them", () => {
    // ఆర్థికం is the Finance page's title.
    expect(te_("finance.title")).toBe("ఆర్థికం");
    expect(te_("purchases.review.financeEntry")).toContain("ఫైనాన్స్");
    expect(rowOf("purchases.review.financeEntry").flag).toContain("ఆర్థికం");
    // HS's Telugu name, and the rows that still say it bare.
    const hs = te_("taskGen.programme.hs");
    expect(hs).toBe("గొంతువాపు (HS)");
    const quarantineRows = (Object.keys(EN) as MessageKey[]).filter((key) =>
      key.startsWith("health.round.quarantine"),
    );
    const bareHs = quarantineRows.filter((key) => /(?<!\()HS\b/u.test(TE[key] ?? ""));
    expect(bareHs.sort()).toEqual(
      [
        "health.round.quarantineAddWarning",
        "health.round.quarantineNote",
        "health.round.quarantineNoteClosed",
        "health.round.quarantineNoteClosedOne",
        "health.round.quarantineNoteOne",
      ].sort(),
    );
    for (const key of bareHs) expect(rowOf(key).flag, key).toContain(`'${hs}'`);
    // The acronyms: the hint says them bare; the round panel's warning and the
    // duty titles say what the note quotes.
    // quarantine-v2 re-baseline: the protocol v2 gives ET + TT with the day-4
    // drench and FMD on day 11 and 39, so the hint's acronyms sit there.
    const hint = te_("purchases.dialog.createAnimalsHint");
    expect(hint).toContain("ET + TT →");
    expect(hint).toContain("FMD బూస్టర్ →");
    const warning = te_("health.round.quarantineAddWarning");
    expect(warning).toContain(te_("taskGen.programme.fmd"));
    expect(warning).toContain(`${te_("taskGen.programme.et")} + ధనుర్వాతం`);
    // quarantine-v2 re-baseline: the day-20 ET + Tetanus duty is the day-4
    // ET + TT dose 1, and the FMD duty names గాలికుంటు (FMD).
    expect(te_("taskGen.quarantine_et_dose1")).toContain("ET + TT");
    expect(te_("taskGen.quarantine_fmd_vaccine")).toContain(te_("taskGen.programme.fmd"));
    const acronymNote = rowOf("purchases.dialog.createAnimalsHint").flag;
    for (const text of ["ET+TT", "FMD", `'${te_("taskGen.programme.et")} + ధనుర్వాతం'`, `'${te_("taskGen.programme.fmd")}'`]) {
      expect(acronymNote, text).toContain(text);
    }
  });

  it("asks one check word of the tab, the button and the cleaning note, quoting each", () => {
    const tab = te_("tasks.tab.awaiting");
    const button = te_("tasks.verify");
    const note = te_("tasks.recurConfirm.verifyNote");
    expect(tab).toContain("ధృవీకరణ");
    expect(button).toBe("ధృవీకరించు");
    expect(note).toContain("ఆ తనిఖీ వల్ల");
    for (const key of ["tasks.recurConfirm.verifyNote", "tasks.tab.awaiting", "tasks.verify"]) {
      const flag = rowOf(key).flag;
      for (const text of [`'${tab}'`, `'${button}'`, "తనిఖీ", "ధృవీకరణ"]) {
        expect(flag, `${key}: ${text}`).toContain(text);
      }
    }
    // The duties-01 note stays: the extension adds to it.
    expect(rowOf("tasks.recurConfirm.verifyNote").flag).toContain("New in duties-01");
  });

  it("proposes a farm word for an animal on the farm, and quotes the list's empty line", () => {
    expect(teluguEnumLabel("status", "ACTIVE")).toBe("సక్రియం");
    const flag = rowOf("status.ACTIVE").flag;
    expect(flag).toContain("'ఫారంలో ఉన్నవి'");
    expect(flag).toContain(`'${te_("animals.empty.noneActive")}'`);
    expect(flag).toContain(`'${teluguEnumLabel("status", "INACTIVE")!}'`);
  });

  it("aligns the duty refusal's culled word with the status label and asks for one word everywhere", () => {
    const culled = teluguEnumLabel("status", "CULLED")!;
    expect(EN["serverErrors.alreadyTerminal"]).toContain("culled");
    expect(te_("serverErrors.alreadyTerminal")).toContain(`లేదా ${culled}`);
    expect(te_("serverErrors.alreadyTerminal")).not.toContain("తీసివేయబడింది");
    // Each place the culled note quotes says what the note says it does.
    expect(te_("picker.candidates.cullSuffix")).toContain("తొలగించడానికి ఎంపిక");
    expect(te_("dashboard.cull.bannerPrefix")).toContain("కల్ అభ్యర్థి(లు)");
    expect(te_("reports.breeding.cullCandidates")).toContain("కల్ అభ్యర్థులు");
    expect(te_("simulation.token.cull")).toBe("కల్లింగ్");
    expect(te_("planner.stage.culled")).toBe("తొలగించినవి");
    expect(Object.values(TE).some((value) => value?.includes("తొలగింపులు"))).toBe(true);
    expect(te_("account.delete.start")).toContain("తొలగించ");
    for (const key of ["status.CULLED", "serverErrors.alreadyTerminal"]) {
      const flag = rowOf(key).flag;
      expect(flag, key).toContain("one word for 'culled'");
      expect(flag, key).toContain(`'${culled}'`);
    }
  });

  it("gives the next-due warnings the field label's words and the round notes their alternatives", () => {
    const fieldLabel = te_("health.form.nextDueLabel");
    expect(fieldLabel).toBe("తర్వాతి గడువు తేదీ");
    for (const key of [
      "health.form.nextDueShortWarning",
      "health.form.nextDueShortWarningOne",
      "health.form.nextDueShortWarningRepeat",
      "health.form.nextDueShortWarningRepeatOne",
      "serverErrors.nextDueShortGap",
    ] as const) {
      expect(te_(key), key).toContain("తదుపరి తేదీ");
      expect(rowOf(key).flag, key).toContain(`'${fieldLabel}'`);
    }
    // The words the alternatives replace are on those screens.
    expect(te_("health.round.quarantineAddWarning")).toContain("ముందే ముగిస్తే");
    for (const key of ["health.round.quarantineNote", "health.round.quarantineNoteOne"] as const) {
      expect(te_(key), key).toContain("ముగిసి ఉంటే");
    }
    for (const key of [
      "health.round.quarantineAddWarning",
      "health.round.quarantineNote",
      "health.round.quarantineNoteOne",
    ] as const) {
      expect(te_(key), key).toContain("ఇంకా తెరిచి ఉంటే");
      const flag = rowOf(key).flag;
      expect(flag, key).toContain("'ముందే ముగిసిపోతే'");
      expect(flag, key).toContain("'ఇంకా పూర్తి కాకపోతే'");
    }
  });

  it("names the deworming record type by the glossary word the duty chip and programme also say", () => {
    const { deworm } = TE_CORE_TERMS;
    expect(teluguEnumLabel("eventType", "DEWORMING")).toBe(deworm.word);
    expect(teluguEnumLabel("taskCategory", "DEWORMING")).toContain(deworm.word);
    expect(te_("taskGen.programme.deworming")).toBe(deworm.word);
    const flag = rowOf("eventType.DEWORMING").flag;
    expect(flag).toContain(deworm.alternative);
    expect(
      NATIVE_REVIEW_FLAGS.some((entry) => entry.key === "eventType.DEWORMING" && entry.watch === deworm.word),
    ).toBe(true);
  });

  it("names only catalog keys, enum codes or source files in the te-fu-03 notes", () => {
    const dangling: string[] = [];
    for (const key of TE_FU_03_KEYS) {
      const flag = rowOf(key).flag;
      for (const match of flag.matchAll(/\b[a-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_*]+)+/g)) {
        const named = match[0];
        if (/\.(?:ts|tsx|mjs|md)$/.test(named)) continue;
        if (named.endsWith(".*")) {
          const prefix = named.slice(0, -1);
          if (![...EN_KEYS].some((candidate) => candidate.startsWith(prefix))) dangling.push(`${key}: ${named}`);
          continue;
        }
        if (EN_KEYS.has(named)) continue;
        const dot = named.indexOf(".");
        const kind = named.slice(0, dot) as EnumKind;
        if (enumCodes(kind).includes(named.slice(dot + 1))) continue;
        dangling.push(`${key}: ${named}`);
      }
    }
    expect(dangling).toEqual([]);
  });
});
