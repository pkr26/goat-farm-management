/**
 * The Telugu native-review packet (te-fu-01): docs/i18n/telugu-review-packet.md
 * is the fresh build of review-packet.ts, so a new or changed Telugu string a
 * worker acts on cannot reach the tablet without reaching the reviewer. The
 * packet covers every generated duty title, the herd-round panel, the pen
 * sets, the health and duty refusals, the kidding history and the duty and
 * mortality enums, flags the known suspects, and carries the decision-8 gate.
 */

import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { enumCodes } from "@/lib/enum-labels";

import en, { type MessageKey } from "./en";
import te from "./te";
import { TE_CORE_TERMS } from "./te-glossary";
import {
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  NATIVE_REVIEW_REFUSAL_KEYS,
  REVIEW_PACKET_PATH,
  buildTeluguReviewPacket,
  markdownCell,
  reviewSections,
} from "./review-packet";

const FRONTEND = join(import.meta.dirname, "..", "..", "..");
const PACKET_FILE = join(FRONTEND, "..", REVIEW_PACKET_PATH);
const KEYS = Object.keys(en) as MessageKey[];

const ROWS = reviewSections().flatMap((section) => section.rows);
const ROW_BY_KEY = new Map(ROWS.map((row) => [row.key, row]));

function flagNotes(key: string): string {
  return (ROW_BY_KEY.get(key)?.flags ?? []).join(" ");
}

describe("the committed Telugu review packet", () => {
  it("is the fresh build of the catalogs, so no new or changed string skips review", () => {
    expect(existsSync(PACKET_FILE), `${REVIEW_PACKET_PATH} is missing: run node scripts/build-telugu-review-packet.mjs`).toBe(true);
    // A mismatch means a catalog string changed: rebuild the packet with
    // `node scripts/build-telugu-review-packet.mjs` (from frontend/).
    expect(readFileSync(PACKET_FILE, "utf8")).toBe(buildTeluguReviewPacket());
  });

  it("is what the build script writes, and the script's check mode passes", () => {
    const output = execFileSync(
      process.execPath,
      [join(FRONTEND, "scripts", "build-telugu-review-packet.mjs"), "--check"],
      { cwd: FRONTEND, encoding: "utf8" },
    );
    expect(output).toContain(REVIEW_PACKET_PATH);
  }, 60_000);

  it("carries the decision-8 gate in its header", () => {
    const packet = buildTeluguReviewPacket();
    const header = packet.slice(0, packet.indexOf("## 1. "));
    for (const phrase of [
      "4 of 5",
      "ISO 17100 5.3.3",
      "360 px",
      "Gboard Telugu",
      "iPad",
      "nothing posts until the final Enter",
      "`onReasonKeyDown`",
      "sign-off notes",
      "Generated: do not edit.",
    ]) {
      expect(header, phrase).toContain(phrase);
    }
    // The IME check names a handler that exists.
    const panel = readFileSync(
      join(FRONTEND, "src", "components", "health-round-progress.tsx"),
      "utf8",
    );
    expect(panel).toContain("function onReasonKeyDown(");
  });
});

describe("the packet's coverage", () => {
  it("lists every key once", () => {
    const seen = ROWS.map((row) => row.key);
    expect(seen.length).toBe(new Set(seen).size);
  });

  it("lists every generated duty title, the batch label, the round panel, the pen sets and the kidding history", () => {
    const covered = KEYS.filter(
      (key) =>
        key.startsWith("taskGen.") ||
        key.startsWith("health.round.") ||
        key.startsWith("health.form.chunk") ||
        key.startsWith("health.form.penSet") ||
        key.startsWith("health.void.") ||
        key.startsWith("kidding.history.") ||
        key === "tasks.batchDutyTitle",
    );
    expect(covered.filter((key) => key.startsWith("taskGen.")).length).toBeGreaterThan(60);
    expect(covered.filter((key) => !ROW_BY_KEY.has(key))).toEqual([]);
    for (const key of [
      "taskGen.birthing_kit_check",
      "taskGen.buck_rotation",
      "taskGen.ectoparasite_spray_round",
      "taskGen.month.3",
      "taskGen.programme.goat_pox",
      "health.round.finishPendingChange",
      "health.form.chunkProgress",
      "health.form.penSetProgress",
      "kidding.history.colostrumYes",
    ]) {
      expect(ROW_BY_KEY.has(key), key).toBe(true);
    }
  });

  it("lists every duty category and mortality cause, in both languages", () => {
    for (const kind of ["taskCategory", "mortalityCause"] as const) {
      const codes = enumCodes(kind);
      expect(codes.length, kind).toBeGreaterThan(10);
      for (const code of codes) {
        const row = ROW_BY_KEY.get(`${kind}.${code}`);
        expect(row, `${kind}.${code}`).toBeDefined();
        expect(row!.en).not.toBe(code);
      }
    }
    expect(ROW_BY_KEY.get("taskCategory.KIDDING_WATCH")?.te).toBe("పిల్లల కోసం గమనింపు");
  });

  it("lists the health and duty refusals, and every herd-round or health sentence the server mapping names", () => {
    expect(NATIVE_REVIEW_REFUSAL_KEYS.every((key) => key.startsWith("serverErrors."))).toBe(true);
    const mapping = readFileSync(join(FRONTEND, "src", "lib", "server-error-phrases.ts"), "utf8");
    const named = [...mapping.matchAll(/"((?:serverErrors|health)\.[\w.]+)"/g)].map((match) => match[1]!);
    // The rest of the mapping: sign-in, sessions, generic families and the
    // feeding and kidding refusals, outside this packet's scope.
    const outOfScope = new Set([
      "serverErrors.sessionExpired",
      "serverErrors.permissionDenied",
      "serverErrors.validationRejected",
      "serverErrors.tooManyAttempts",
      "serverErrors.lifecycleConflict",
      "serverErrors.quotaExceeded",
      "serverErrors.staleState",
      "serverErrors.invalidPin",
      "serverErrors.currentPasswordIncorrect",
      "serverErrors.idempotencyConflict",
      "serverErrors.kiddingNeedsPregnancy",
      "serverErrors.acidifierForDoes",
      "serverErrors.feedPriceNeedsFinance",
      "serverErrors.feedingVoidNotAllowed",
      "serverErrors.feedingAlreadyCancelled",
    ]);
    expect(named.length).toBeGreaterThan(20);
    const missing = named.filter((key) => !outOfScope.has(key) && !ROW_BY_KEY.has(key));
    expect(missing).toEqual([]);
    for (const key of outOfScope) expect(named, key).toContain(key);
  });

  it("keeps the extra keys real, unique and outside the other sections", () => {
    const extras = new Set<string>(NATIVE_REVIEW_EXTRA_KEYS);
    expect(extras.size).toBe(NATIVE_REVIEW_EXTRA_KEYS.length);
    for (const key of NATIVE_REVIEW_EXTRA_KEYS) expect(KEYS, key).toContain(key);
    const sections = reviewSections();
    const others = sections.slice(0, -1).flatMap((section) => section.rows.map((row) => row.key));
    expect(others.filter((key) => extras.has(key))).toEqual([]);
    expect(sections.at(-1)!.rows.map((row) => row.key)).toEqual([...NATIVE_REVIEW_EXTRA_KEYS]);
  });

  it("enters the strings this run's health follow-ups added outside the sections", () => {
    for (const key of [
      "health.form.alreadyRecordedLeftOut",
      "health.form.nextDueShortWarning",
      "health.form.givenBeforePurchase",
      "health.form.alreadyDosedMarked",
      "health.validation.productForPenSets",
      "health.toast.dutyClosedAlreadyDosed",
    ]) {
      expect(NATIVE_REVIEW_EXTRA_KEYS, key).toContain(key);
    }
  });
});

describe("the packet's flags", () => {
  it("points every flag at a row whose Telugu still holds the flagged text", () => {
    const stale: string[] = [];
    for (const flag of NATIVE_REVIEW_FLAGS) {
      const row = ROW_BY_KEY.get(flag.key);
      if (row === undefined) {
        stale.push(`${flag.key}: not in the packet`);
      } else if (flag.watch !== undefined && !(row.te ?? "").includes(flag.watch)) {
        stale.push(`${flag.key}: no longer says ${flag.watch} — ${row.te}`);
      }
    }
    expect(stale).toEqual([]);
  });

  it("flags the suspects the reviewer must look at", () => {
    const suspects: [string, string][] = [
      ["taskGen.kidding_watch", "పిల్లల గమనింపు"],
      ["taskGen.kidding_watch_due", "పిల్లల గమనింపు"],
      ["taskCategory.KIDDING_WATCH", "ఈత గమనింపు"],
      ["taskGen.kidding_watch", "కండరాలు"],
      ["taskGen.kidding_stall_cleanout", "గడ్డి పరుపు"],
      ["taskGen.quarantine_fmd_vaccine", "నిష్క్రియ రకం"],
      ["taskGen.quarantine_release", "{bucket} కు"],
      ["taskGen.buck_rotation", "అంతఃసంతాన నిర్వహణ"],
      ["taskGen.ectoparasite_spray_round", "బాహ్య పరాన్నజీవి"],
      ["taskGen.wean_kids", "తల్లి మేక → {bucket}"],
      ["kidding.history.colostrumYes", "జున్ను పాలు ఇవ్వలేదు"],
      ["kidding.history.colostrumNo", "2 h"],
      ["tasks.batchDutyTitle", "health.log.batchTarget"],
      ["tasks.batchDutyTitle", "purchases.detail.title"],
      ["tasks.batchDutyTitle", "picker.batch.optionLabel"],
    ];
    for (const [key, text] of suspects) expect(flagNotes(key), key).toContain(text);
  });

  it("flags every Telugu string the hfu clusters asked a native speaker to read", () => {
    for (const key of [
      "taskGen.quarantine_release_catch_up_round",
      "health.round.quarantineNote",
      "health.round.quarantineNoteOne",
      "health.round.quarantineNoteClosed",
      "health.round.quarantineNoteClosedOne",
      "health.round.quarantineNoteLater",
      "health.round.quarantineNoteLaterOne",
      "health.round.explainer",
      "health.round.add",
      "health.round.addAnimal",
      "health.round.youngStockNoteOne",
      "health.round.youngStockNoteGap",
      "health.round.youngStockNoteGapOne",
      "health.round.alsoAskedBy",
      "health.round.quarantineAddWarning",
      "health.round.quarantineAddWarningLater",
      "health.round.quarantineAddConfirm",
      "serverErrors.quarantineRoundAddition",
      "health.round.targetLeft",
      "health.form.vetLabel",
    ]) {
      expect(flagNotes(key), key).not.toBe("");
    }
    expect(flagNotes("health.form.vetLabel")).toContain("పశువైద్యుడు");
  });

  it("flags a key with no Telugu as showing English", () => {
    const missing = ROWS.filter((row) => row.te === undefined);
    for (const row of missing) expect(row.flags[0]).toBe("No Telugu yet: the English shows.");
  });
});

describe("te-fu-02's additions to the packet", () => {
  const { deworm, dip } = TE_CORE_TERMS;
  const TE = te as Readonly<Partial<Record<MessageKey, string>>>;

  it("enters every string te-fu-02 changed outside the sections, each flagged", () => {
    for (const key of [
      "kidding.dialog.navelLabel",
      "owner.overview.watch",
      "owner.overview.description",
      "tasks.form.animalHelp",
      "health.page.description",
      "health.log.emptyDescription",
      "animalDetail.healthEvents.emptyDescription",
      "purchases.form.historyHint",
      "simulation.help.field.costs.vet_per_animal_per_year",
      "screening.check.description",
      "animals.validation.workflowBuckets",
      "finance.loading",
      "finance.loadFailed",
      "finance.retry",
      "simulation.help.field.sales.festival_hold_months",
    ] as const) {
      expect(NATIVE_REVIEW_EXTRA_KEYS, key).toContain(key);
      expect(flagNotes(key), key).toContain("te-fu-02");
    }
  });

  it("flags every deworming row, the programme label and the alternative word", () => {
    for (const key of [
      "taskCategory.DEWORMING",
      "taskGen.deworming_round",
      "taskGen.quarantine_deworm",
      "taskGen.quarantine_fecal_exam",
      "taskGen.kid_weaning_parasite_check",
      "taskGen.programme.deworming",
      "purchases.dialog.createAnimalsHint",
      "serverErrors.healthBeforePurchaseOther",
      "health.round.quarantineAddWarning",
      "health.round.quarantineAddWarningLater",
    ]) {
      expect(ROW_BY_KEY.get(key)?.te, key).toContain(deworm.word);
      expect(flagNotes(key), key).toContain("te-fu-02");
    }
    expect(ROW_BY_KEY.get("taskGen.programme.deworming")?.te).toBe(deworm.word);
    expect(flagNotes("taskCategory.DEWORMING")).toContain(deworm.alternative);
    expect(flagNotes("taskGen.programme.deworming")).toContain(deworm.alternative);
  });

  it("flags the dip keys, the నుంచి / నుండి choice and the kidding words that change together", () => {
    expect(flagNotes("kidding.dialog.navelLabel")).toContain("ముంచారా?");
    for (const key of ["kidding.history.navelYes", "kidding.history.navelNo", "taskGen.ectoparasite_spray_round"]) {
      expect(flagNotes(key), key).toContain(dip.word);
    }
    expect(flagNotes("health.round.targetLeft")).toContain("నుంచి");
    expect(flagNotes("health.round.targetLeft")).toContain("నుండి");
    expect(flagNotes("taskCategory.KIDDING_DUE")).toContain("nav.kidding");
    for (const key of ["owner.overview.watch", "owner.overview.description"]) {
      expect(ROW_BY_KEY.get(key)?.te, key).toContain("కిడ్డింగ్ వాచ్");
      expect(flagNotes(key), key).toContain("kidding_watch");
    }
    for (const key of ["taskGen.kidding_watch", "taskGen.kidding_watch_due", "taskCategory.KIDDING_WATCH"]) {
      expect(flagNotes(key), key).toContain("owner.overview.watch");
    }
  });

  it("puts the walkthrough sentence and the deworming word into the crew word test", () => {
    const packet = buildTeluguReviewPacket();
    const gate = packet.slice(packet.indexOf("1. **Crew word test.**"), packet.indexOf("2. **Second reviser.**"));
    const walkthrough = TE["screening.check.description"]!.split(":")[0]!;
    expect(walkthrough).toBe("ఒక్కో దొడ్డి దగ్గరికి వెళ్లండి");
    expect(gate).toContain(walkthrough);
    expect(gate).toContain(deworm.word);
    expect(gate).toContain(deworm.alternative);
    const glossary = packet.slice(packet.indexOf("## The glossary in force"), packet.indexOf("## How to read a row"));
    expect(glossary).toContain(`Deworming: ${deworm.word}`);
  });
});

describe("the packet's Markdown", () => {
  it("escapes the table separator and inline markup in catalog values", () => {
    expect(markdownCell("a | b <farm> *x* `z` \\ {age_months}")).toBe(
      "a \\| b \\<farm> \\*x\\* \\`z\\` \\\\ {age_months}",
    );
    expect(markdownCell("line one\n  line two")).toBe("line one line two");
  });

  it("renders one table row per key with four cells", () => {
    const tableRows = buildTeluguReviewPacket()
      .split("\n")
      .filter((line) => line.startsWith("| `"));
    expect(tableRows.length).toBe(ROWS.length);
    for (const line of tableRows) {
      // Unescaped pipes only: the row's own five separators.
      expect(line.replace(/\\\|/g, "").split("|").length, line).toBe(6);
    }
  });

  it("shows real titles with the pen names filled in", () => {
    const packet = buildTeluguReviewPacket();
    expect(packet).toContain("G-101 ను గర్భం B దొడ్డికి మార్చండి (గర్భం 100వ రోజు — దాణా పెంపు)");
    expect(packet).toContain("[బ్యాచ్ #12] రోజు 45:");
  });
});
