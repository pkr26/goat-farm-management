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

import { CORRECTION_KEYS } from "@/app/(app)/feeding/save-messages";
import { enumCodes, teluguEnumLabel } from "@/lib/enum-labels";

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
    // duties-fu-03: besides the serverErrors sentences, the tablet's own
    // answer to the weighing refusal sits beside the web board's.
    const tabletRefusals = new Set<string>(["worker.weighingNeedsWeights"]);
    expect(
      NATIVE_REVIEW_REFUSAL_KEYS.filter(
        (key) => !key.startsWith("serverErrors.") && !tabletRefusals.has(key),
      ),
    ).toEqual([]);
    const mapping = readFileSync(join(FRONTEND, "src", "lib", "server-error-phrases.ts"), "utf8");
    const named = [...mapping.matchAll(/"((?:serverErrors|health)\.[\w.]+)"/g)].map((match) => match[1]!);
    // The rest of the mapping: sign-in, sessions, generic families and the
    // feeding and kidding refusals, outside the refusals section (the feeding
    // ones are under Other keys since feeding-fu-03).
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
      // quarantine-v2 re-baseline: the day-13 fecal exam duty is gone.
      "taskGen.kid_weaning_parasite_check",
      "taskGen.programme.deworming",
      "purchases.dialog.createAnimalsHint",
      // serverErrors.healthBeforePurchaseOther left this list in health-fu-04:
      // rewritten to name the animal, it no longer mentions deworming.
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

describe("feeding-fu-03's additions to the packet", () => {
  /** Every te string batch 4's late clusters (ui-bug-02, ui-bug-03, ui-bug-04,
   *  feeding-05, feeding-fu-02) added or changed outside the duty titles,
   *  then the two hints feeding-fu-03 changed. */
  const BATCH_4_LATE = [
    "worker.loadFailed.title",
    "worker.loadFailed.description",
    "serverErrors.feedPriceNeedsFinance",
    "feedingInventory.priceHint",
    "feeding.dispensedToast",
    "feeding.overPlan.confirm",
    "feeding.overPlan.yes",
    "feeding.overPlan.change",
    "feeding.entry.undo",
    "feeding.entry.correct",
    "feeding.entry.voided",
    "feeding.entry.summary",
    "feeding.log.col.actions",
    "feeding.void.title",
    "feeding.void.description",
    "feeding.void.reasonLabel",
    "feeding.void.defaultReason",
    "feeding.void.reasonRequired",
    "feeding.void.confirm",
    "feeding.void.cancelling",
    "feeding.void.keep",
    "feeding.void.toast",
    "feeding.correct.title",
    "feeding.correct.original",
    "feeding.correct.description",
    "feeding.correct.onlyCancel",
    "feeding.correct.submit",
    "serverErrors.feedingVoidNotAllowed",
    "serverErrors.feedingAlreadyCancelled",
    "feedingInventory.col.reorderAt",
    "feedingInventory.cardMeta",
    "feedingInventory.cardMetaNoAlerts",
    "tasks.feedStockAutoClosed",
    "tasks.openStock",
    "feedingInventory.reorder.noAlerts",
    "feedingInventory.reorder.edit",
    "feedingInventory.reorder.editAria",
    "feedingInventory.reorder.title",
    "feedingInventory.reorder.hint",
    "feedingInventory.reorder.label",
    "feedingInventory.reorder.save",
    "feedingInventory.reorder.saving",
    "feedingInventory.reorder.savedToast",
    "feedingInventory.reorder.offToast",
    "feedingInventory.lowFilter.showing",
    "feedingInventory.lowFilter.showAll",
    "feedingInventory.lowFilter.empty",
    "feedingInventory.validation.levelRequired",
    "feedingInventory.validation.levelPositive",
    "feedingInventory.validation.levelMax",
    "feedingInventory.validation.levelGrams",
    "feeding.ration.statusAutomatic",
    "feeding.ration.idleDescription",
    "feedingInventory.addStockHint",
  ] as const;

  it("enters every string batch 4's late clusters and feeding-fu-03 added or changed, each flagged", () => {
    for (const key of BATCH_4_LATE) {
      expect(NATIVE_REVIEW_EXTRA_KEYS, key).toContain(key);
      expect(ROW_BY_KEY.get(key)?.te, key).toBeDefined();
      expect(flagNotes(key), key).not.toBe("");
    }
    // Their duty titles are in the duty titles section.
    for (const key of ["taskGen.feed_reorder_group", "taskGen.feed_reorder_group_one"] as const) {
      expect(NATIVE_REVIEW_EXTRA_KEYS, key).not.toContain(key);
      expect(ROW_BY_KEY.has(key), key).toBe(true);
    }
  });

  it("puts the four plain-imperative buttons to the reviewer together", () => {
    for (const key of ["feeding.entry.undo", "feeding.entry.correct", "common.cancel", "common.retry"] as const) {
      const notes = flagNotes(key);
      expect(notes, key).toContain("Button register");
      for (const other of ["feeding.entry.undo", "feeding.entry.correct", "common.cancel", "common.retry"]) {
        expect(notes, `${key} names ${other}`).toContain(other);
      }
    }
    expect(ROW_BY_KEY.get("feeding.entry.correct")?.te).toBe("సరిచేయి");
    expect(flagNotes("feeding.entry.correct")).toContain("Dispensing history");
  });

  it("flags the kilo verb agreement in the cancel toast", () => {
    expect(ROW_BY_KEY.get("feeding.void.toast")?.te).toContain("చేరింది");
    expect(flagNotes("feeding.void.toast")).toContain("Verb agreement");
    expect(flagNotes("feeding.void.toast")).toContain("కిలోలు");
  });

  it("flags the two Add stock hints with what each reader must take from them", () => {
    const addStock = ROW_BY_KEY.get("feedingInventory.addStockHint");
    expect(addStock?.te).toBe(te["feedingInventory.addStockHint"]);
    expect(addStock?.te).toContain("మళ్ళీ చేర్చకండి");
    expect(flagNotes("feedingInventory.addStockHint")).toContain("feeding-fu-03");
    expect(flagNotes("feedingInventory.addStockHint")).toContain("do not add it again");
    expect(ROW_BY_KEY.get("feedingInventory.priceHint")?.te).toContain("ఆర్థికం");
    expect(flagNotes("feedingInventory.priceHint")).toContain("feeding-fu-03");
    expect(flagNotes("feedingInventory.priceHint")).toContain("ధరను వారే నమోదు చేస్తారు");
  });

  it("writes the new rows into the committed packet", () => {
    const packet = readFileSync(PACKET_FILE, "utf8");
    for (const key of ["feeding.entry.correct", "feedingInventory.addStockHint", "feeding.void.toast"]) {
      expect(packet, key).toContain(`| \`${key}\` |`);
    }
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

describe("te-fu-03's additions to the packet", () => {
  const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
  const { deworm } = TE_CORE_TERMS;

  it("lists the animal status family, the deworming record type, the SMS kidding-watch class and the range line", () => {
    for (const code of enumCodes("status")) {
      const row = ROW_BY_KEY.get(`status.${code}`);
      expect(row, `status.${code}`).toBeDefined();
      expect(row!.te, `status.${code}`).toBe(teluguEnumLabel("status", code));
    }
    expect(ROW_BY_KEY.get("status.ACTIVE")?.te).toBe("సక్రియం");
    expect(flagNotes("status.ACTIVE")).toContain("ఫారంలో ఉన్నవి");
    expect(ROW_BY_KEY.get("eventType.DEWORMING")?.te).toBe(deworm.word);
    expect(flagNotes("eventType.DEWORMING")).toContain(deworm.alternative);
    for (const key of [
      "team.notifications.class.kidding_watch",
      "pagination.showing",
      "purchases.review.financeEntry",
    ] as const) {
      expect(NATIVE_REVIEW_EXTRA_KEYS, key).toContain(key);
      expect(ROW_BY_KEY.get(key)?.te, key).toBe(TE[key]);
      expect(flagNotes(key), key).not.toBe("");
    }
    // Already in the kidding history section; flagged for its range line.
    expect(NATIVE_REVIEW_EXTRA_KEYS).not.toContain("kidding.history.paginationLabel");
    expect(flagNotes("kidding.history.paginationLabel")).toContain("pagination.showing");
  });

  it("puts the new enum rows in a section of their own, before the other keys", () => {
    const sections = reviewSections();
    const enums = sections.find((section) => section.rows.some((row) => row.key === "status.ACTIVE"));
    expect(enums).toBeDefined();
    expect(enums!.rows.map((row) => row.key)).toEqual([
      ...enumCodes("status").map((code) => `status.${code}`),
      "eventType.DEWORMING",
    ]);
    expect(sections.indexOf(enums!)).toBe(sections.length - 2);
  });

  it("spells out the insurance word count and flags the duty title", () => {
    const note = flagNotes("taskCategory.INSURANCE");
    expect(note).toContain("బీమా is the standard spelling");
    expect(note).toContain("frontend-06");
    expect(note).toContain("taskGen.insurance_renewal");
    expect(ROW_BY_KEY.get("taskGen.insurance_renewal")?.te).toContain("భీమా");
    expect(flagNotes("taskGen.insurance_renewal")).toContain("బీమా");
  });

  it("names the SMS alert class wherever the kidding-watch names are put together, and the preview says the duty's word", () => {
    for (const key of [
      "taskGen.kidding_watch",
      "taskGen.kidding_watch_due",
      "owner.overview.watch",
      "owner.overview.description",
      "team.notifications.class.kidding_watch",
    ]) {
      expect(flagNotes(key), key).toContain("team.notifications.class.kidding_watch");
      expect(flagNotes(key), key).toContain("పిల్లల పుట్టుక నిఘా");
    }
    const heading = TE["taskGen.kidding_watch"]!.split(":")[0]!;
    expect(heading).toBe("పిల్లల గమనింపు");
    expect(TE["breeding.pregnancy.preview.duties"]).toContain(`, ${heading})`);
    expect(TE["breeding.pregnancy.preview.duties"]).not.toContain("ప్రసవ గమనింపు");
    expect(flagNotes("breeding.pregnancy.preview.duties")).toContain("te-fu-03");
  });

  it("flags the decision-8 words: ఆర్థికం, HS's Telugu name and the bare acronyms", () => {
    expect(flagNotes("purchases.review.financeEntry")).toContain("ఆర్థికం");
    expect(ROW_BY_KEY.get("purchases.review.financeEntry")?.te).toContain("ఫైనాన్స్");
    expect(TE["taskGen.programme.hs"]).toBe("గొంతువాపు (HS)");
    for (const key of [
      "health.round.quarantineAddWarning",
      "health.round.quarantineNote",
      "health.round.quarantineNoteOne",
      "health.round.quarantineNoteClosed",
      "health.round.quarantineNoteClosedOne",
    ]) {
      expect(flagNotes(key), key).toContain("గొంతువాపు (HS)");
    }
    const hint = flagNotes("purchases.dialog.createAnimalsHint");
    expect(hint).toContain("ET+TT");
    expect(hint).toContain("FMD");
  });

  it("asks for one verify word across the board's tab, its button and the cleaning note", () => {
    const notes = flagNotes("tasks.recurConfirm.verifyNote");
    for (const text of ["ధృవీకరణ", "ధృవీకరించు", "తనిఖీ", "tasks.tab.awaiting", "tasks.verify"]) {
      expect(notes, text).toContain(text);
    }
    expect(TE["tasks.tab.awaiting"]).toContain("ధృవీకరణ");
    expect(TE["tasks.verify"]).toBe("ధృవీకరించు");
  });

  it("says culled with the status label's word in the duty refusal, and asks for one word", () => {
    const culled = teluguEnumLabel("status", "CULLED")!;
    expect(culled).toBe("తొలగించబడింది");
    expect(TE["serverErrors.alreadyTerminal"]).toContain(culled);
    expect(TE["serverErrors.alreadyTerminal"]).not.toContain("తీసివేయబడింది");
    for (const key of ["serverErrors.alreadyTerminal", "status.CULLED"]) {
      expect(flagNotes(key), key).toContain("one word for 'culled'");
    }
  });

  it("gives the hfu-16 and hfu-13 rows the reviewer's alternatives", () => {
    const fieldLabel = TE["health.form.nextDueLabel"]!;
    expect(fieldLabel).toBe("తర్వాతి గడువు తేదీ");
    for (const key of [
      "health.form.nextDueShortWarning",
      "health.form.nextDueShortWarningOne",
      "health.form.nextDueShortWarningRepeat",
      "health.form.nextDueShortWarningRepeatOne",
    ]) {
      expect(flagNotes(key), key).toContain(fieldLabel);
    }
    for (const key of [
      "health.round.quarantineAddWarning",
      "health.round.quarantineNote",
      "health.round.quarantineNoteOne",
    ]) {
      expect(flagNotes(key), key).toContain("ముందే ముగిసిపోతే");
      expect(flagNotes(key), key).toContain("ఇంకా పూర్తి కాకపోతే");
    }
  });

  it("writes the new rows into the committed packet", () => {
    const packet = readFileSync(PACKET_FILE, "utf8");
    for (const key of [
      "status.ACTIVE",
      "status.CULLED",
      "eventType.DEWORMING",
      "team.notifications.class.kidding_watch",
      "pagination.showing",
      "purchases.review.financeEntry",
    ]) {
      expect(packet, key).toContain(`| \`${key}\` |`);
    }
  });
});

describe("feeding-fu-04's additions to the packet", () => {
  const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
  /** The extras feeding-fu-04 inserted (confirm and statusAutomatic were
   *  already extras: they get flags only). */
  const INSERTED: readonly MessageKey[] = [
    "feeding.overPlan.confirmDone",
    "feeding.overPlan.notRecorded",
    "feeding.overPlan.notRecordedDone",
    "feeding.dispense.notRecordedFarmChanged",
    "feeding.plan.belowNeed",
    "feeding.plan.belowNeedCrew",
    ...CORRECTION_KEYS,
  ];
  /** Every te string feeding-fu-04 added or changed, plus belowNeed. */
  const FLAGGED: readonly MessageKey[] = [
    "feeding.overPlan.confirm",
    "feeding.ration.statusAutomatic",
    ...INSERTED,
  ];

  it("inserts each extra once, before te-fu-03's tail", () => {
    expect(INSERTED).toHaveLength(21);
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of INSERTED) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
    }
  });

  it("gives each new or changed string one row with today's Telugu and a live feeding-fu-04 flag", () => {
    expect(FLAGGED).toHaveLength(23);
    for (const key of FLAGGED) {
      expect(ROWS.filter((row) => row.key === key), key).toHaveLength(1);
      expect(ROW_BY_KEY.get(key)?.te, key).toBe(TE[key]);
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("feeding-fu-04"),
      );
      expect(flags, key).toHaveLength(1);
      expect(flags[0].watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0].watch);
    }
  });

  it("tells the reviewer that a correction never says 'record it again'", () => {
    for (const key of CORRECTION_KEYS) {
      const note = NATIVE_REVIEW_FLAGS.find(
        (flag) => flag.key === key && flag.note.includes("feeding-fu-04"),
      )?.note;
      expect(note, key).toContain(
        "never 'record it again' (a new entry beside the old one would count the feed twice)",
      );
    }
    expect(flagNotes("feeding.correct.alreadyCancelled")).toContain(
      "may be the reader's own earlier correction",
    );
    expect(flagNotes("feeding.correct.alreadyCancelled")).toContain("never read as 'not corrected'");
  });

  it("names only keys the catalogs hold, and no section by number", () => {
    const notes = NATIVE_REVIEW_FLAGS.filter((flag) => flag.note.includes("feeding-fu-04"));
    for (const flag of notes) {
      for (const [named] of flag.note.matchAll(/\b(?:feeding|serverErrors|common|worker|farmSelect)\.[\w.]+\w/g)) {
        expect(KEYS, `${flag.key}: ${named}`).toContain(named);
      }
      expect(flag.note).not.toMatch(/section \d/i);
    }
  });

  it("writes the rows into the committed packet", () => {
    const packet = readFileSync(PACKET_FILE, "utf8");
    for (const key of FLAGGED) {
      expect(packet, key).toContain(`| \`${key}\` |`);
    }
  });
});
