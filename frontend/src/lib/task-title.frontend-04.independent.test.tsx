/**
 * frontend-04 independent verification (round 1): quarantine duty titles name
 * their purchase batch (fe-i18n-telugu-1).
 *
 * Every purchase batch gets the same protocol duties (quarantine-v2: its
 * scheduled steps), so the batch is
 * the only thing that tells two groups in the quarantine ward apart. These
 * cases attack the resolver from the payloads the backend really sends
 * (GET /api/tasks TaskOut and GET /api/purchases/{id} QuarantineScheduleTaskOut,
 * which has no purchase_batch_id field), from overlapping arrivals, and from
 * every other duty template, which must never gain a batch label.
 */

import { describe, expect, it } from "vitest";

import { translate } from "@/lib/i18n";
import en, { type MessageKey } from "@/lib/i18n/en";
import te from "@/lib/i18n/te";

import { BATCH_DUTY_KEYS, resolveTaskTitle, type TaskTitleSource } from "./task-title";

// quarantine-v2 re-baseline: backend/app/models/helpers.py QUARANTINE_STEPS'
// scheduled steps (HS included): (day, key, English text).
const PROTOCOL: readonly (readonly [number, string, string])[] = [
  [1, "quarantine_arrival_inspection", "Day 1: after rest in shade with water: temperature, weight, FAMACHA, body score and teeth of every goat; skin, mouth, lumps, feet; footbath"],
  [1, "quarantine_dung_sample", "Day 1: before any drench, one pooled dung sample from 10 goats (every goat if fewer; note the tags) for worm, fluke and coccidia eggs; quarantine dung goes to its own heap"],
  [1, "quarantine_rest", "Days 1–3: rest — stover to appetite, electrolyte or jaggery water; feed what the feeding plan shows"],
  [4, "quarantine_deworm", "Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel"],
  [4, "quarantine_et_dose1", "Day 4: ET + TT dose 1, 2 ml under the skin of the neck, in the same handling as the drench"],
  [5, "quarantine_liver_tonic", "Days 5–9: liver tonic in water + Vitamin AD3E injection"],
  [11, "quarantine_ppr_vaccine", "Day 11: PPR vaccine (live), 1 ml under the skin, for the goats listed — fitness check first; the vet supervises"],
  [11, "quarantine_goat_pox_vaccine", "Day 11: Goat Pox vaccine (live), 1 ml under the skin on the other side of the neck, for the goats listed: males and females under 3 months"],
  [11, "quarantine_fmd_vaccine", "Day 11: FMD dose 1 (killed), 1 ml deep in the neck muscle, for the goats listed — only a fever or a sick goat waits"],
  [18, "quarantine_dung_counts", "Day 18: a dung sample from each goat drenched 14 or more days ago, in her own numbered pot, to the lab for a worm egg count"],
  [18, "quarantine_hs_vaccine", "Day 18: HS dose 1 (killed), 1 ml under the skin, for the goats listed"],
  [25, "quarantine_et_booster", "Day 25: ET + TT booster, 2 ml under the skin, for the goats listed (their first dose is 14 or more days old)"],
  [30, "quarantine_vet_visit", "Day 30: vet visit — brucellosis blood test of every female 6 months+ and breeding male; scan every female 3 months+; eyelid and body score; check the males are still penned apart"],
  [39, "quarantine_fmd_booster", "Day 39: FMD booster, 1 ml deep in the neck muscle, for the goats listed (their first dose is 21 or more days old)"],
  [39, "quarantine_hs_booster", "Day 39: HS dose 2 (killed), 1 ml under the skin, for the goats listed"],
  [45, "quarantine_release", "Day 45: 10% zinc sulfate footbath → release to FOUNDATION"],
];
const DEWORM_EN =
  "Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel (leave out a drug the app marks for a goat; no levamisole for a doe whose udder is filling)";

const LANGUAGES = ["en", "te"] as const;
const LABEL = {
  en: (id: number | string) => `[Batch #${id}] `,
  te: (id: number | string) => `[బ్యాచ్ #${id}] `,
} as const;
const ANY_LABEL = /\[(?:Batch|బ్యాచ్) #/g;

function dueOn(arrival: string, day: number): string {
  const date = new Date(`${arrival}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + day - 1);
  return date.toISOString().slice(0, 10);
}

/** GET /api/tasks TaskOut, as services/purchases.py writes it. */
function taskOut(batchId: number, arrival: string, [day, key, english]: readonly [number, string, string]) {
  return {
    title: `[Batch #${batchId}] ${english}`,
    title_key: key,
    title_args: { batch_id: batchId, day, due_date: dueOn(arrival, day) },
    purchase_batch_id: batchId,
  } satisfies TaskTitleSource;
}

/** GET /api/purchases/{id} QuarantineScheduleTaskOut: no purchase_batch_id. */
function scheduleRow(batchId: number, arrival: string, [day, key, english]: readonly [number, string, string]) {
  return {
    title: `[Batch #${batchId}] ${english}`,
    title_key: key,
    title_args: { batch_id: batchId, day, due_date: dueOn(arrival, day) },
  } satisfies TaskTitleSource;
}

function labelCount(text: string): number {
  return text.match(ANY_LABEL)?.length ?? 0;
}

describe("purchase-batch schedule rows (QuarantineScheduleTaskOut, no purchase_batch_id)", () => {
  it.each(PROTOCOL.map((entry) => [entry[1], entry] as const))(
    "%s names its batch from title_args alone, in both languages",
    (_key, entry) => {
      for (const language of LANGUAGES) {
        const rendered = resolveTaskTitle(scheduleRow(27, "2030-01-01", entry), language);
        expect(rendered.startsWith(LABEL[language](27)), `${language}: ${rendered}`).toBe(true);
        expect(labelCount(rendered), language).toBe(1);
        expect(rendered, language).not.toMatch(/\{\w+\}/);
      }
    },
  );
});

describe("one batch label per protocol duty", () => {
  it("never doubles the label, and Telugu never shows the English one", () => {
    for (const entry of PROTOCOL) {
      const duty = taskOut(12, "2030-01-01", entry);
      const english = resolveTaskTitle(duty, "en");
      const telugu = resolveTaskTitle(duty, "te");
      expect(labelCount(english), english).toBe(1);
      expect(labelCount(telugu), telugu).toBe(1);
      expect(telugu, telugu).not.toContain("Batch");
      expect(telugu.startsWith(LABEL.te(12)), telugu).toBe(true);
    }
  });

  it("shows a single label when the args and the batch link disagree", () => {
    // Corrupt or hand-edited rows: whichever id wins, the worker must see
    // exactly one batch, never two side by side.
    for (const entry of PROTOCOL) {
      const duty = { ...taskOut(12, "2030-01-01", entry), purchase_batch_id: 13 };
      for (const language of LANGUAGES) {
        const rendered = resolveTaskTitle(duty, language);
        expect(labelCount(rendered), rendered).toBe(1);
        expect(
          rendered.startsWith(LABEL[language](12)) || rendered.startsWith(LABEL[language](13)),
          rendered,
        ).toBe(true);
      }
    }
  });

  it("prints the largest storable batch id in full", () => {
    const duty = taskOut(2_147_483_647, "2030-01-01", PROTOCOL[3]);
    expect(resolveTaskTitle(duty, "en")).toBe(`[Batch #2147483647] ${DEWORM_EN}`);
    expect(resolveTaskTitle(duty, "te").startsWith(LABEL.te(2_147_483_647))).toBe(true);
  });

  it("does not let a stray 'title' arg replace the protocol instruction", () => {
    const duty = {
      ...taskOut(12, "2030-01-01", PROTOCOL[2]),
      title_args: { batch_id: 12, day: 1, due_date: "2030-01-01", title: "Give grain" },
    };
    expect(resolveTaskTitle(duty, "en")).toBe(
      "[Batch #12] Days 1–3: rest — stover to appetite, electrolyte or jaggery water; feed what the feeding plan shows",
    );
    expect(resolveTaskTitle(duty, "te")).not.toContain("Give grain");
    expect(resolveTaskTitle(duty, "te").startsWith(LABEL.te(12))).toBe(true);
  });

  it("keeps the batch in the backend fallback when the args cannot become text", () => {
    // A non-callable toString makes the catalog render throw; the payload's
    // own English title still carries the batch prefix.
    const duty = {
      ...taskOut(12, "2030-01-01", PROTOCOL[6]),
      title_args: { batch_id: 12, day: { toString: 5 }, due_date: "2030-01-11" },
    };
    for (const language of LANGUAGES) {
      expect(resolveTaskTitle(duty, language)).toBe(`[Batch #12] ${PROTOCOL[6]![2]}`);
    }
  });
});

describe("overlapping batches in the quarantine ward", () => {
  // The finding's scenario plus a third group: #12 arrives 20 Nov, #13 and
  // #14 both arrive 27 Nov (quarantine-v2 re-baseline: day 11 of #12 is day 4
  // of the later two) and share every protocol day.
  const ARRIVALS: readonly (readonly [number, string])[] = [
    [12, "2026-11-20"],
    [13, "2026-11-27"],
    [14, "2026-11-27"],
  ];
  const duties = ARRIVALS.flatMap(([batchId, arrival]) =>
    PROTOCOL.map((entry) => ({ batchId, duty: taskOut(batchId, arrival, entry) })),
  );

  it.each(LANGUAGES)("every duty due on the same day reads differently and names its own batch (%s)", (language) => {
    const byDate = new Map<string, { batchId: number; title: string }[]>();
    for (const { batchId, duty } of duties) {
      const list = byDate.get(duty.title_args.due_date) ?? [];
      list.push({ batchId, title: resolveTaskTitle(duty, language) });
      byDate.set(duty.title_args.due_date, list);
    }
    // 30 Nov: #12 day 11 PPR, goat pox and FMD; #13 and #14 day 4 drench and ET + TT.
    expect([...new Set(byDate.get("2026-11-30")?.map(({ batchId }) => batchId))].sort()).toEqual([12, 13, 14]);
    let sharedDays = 0;
    for (const [date, list] of byDate) {
      if (list.length > 1) sharedDays += 1;
      expect(new Set(list.map(({ title }) => title)).size, date).toBe(list.length);
      for (const { batchId, title } of list) {
        expect(title.startsWith(LABEL[language](batchId)), `${date}: ${title}`).toBe(true);
        expect(labelCount(title), title).toBe(1);
      }
    }
    expect(sharedDays).toBeGreaterThan(5);
  });

  it("gives #13 and #14 the same instruction text once the labels are taken off", () => {
    // Same-day arrivals: only the label differs, so it must be there.
    for (const language of LANGUAGES) {
      for (const entry of PROTOCOL) {
        const a = resolveTaskTitle(taskOut(13, "2026-11-27", entry), language);
        const b = resolveTaskTitle(taskOut(14, "2026-11-27", entry), language);
        expect(a).not.toBe(b);
        expect(a.slice(LABEL[language](13).length)).toBe(b.slice(LABEL[language](14).length));
      }
    }
  });
});

describe("duties outside the quarantine protocol", () => {
  // Generous args: every placeholder any template uses gets a value, so the
  // render succeeds and only the batch label is under test.
  const ARGS = {
    batch_id: 12,
    tag: "G-1",
    due_date: "2030-01-10",
    date: "2030-01-10",
    kidding_date: "2030-01-10",
    days_before: 3,
    month: "January",
    bucket: "FOUNDATION",
    components: ["PPR"],
    age_months: 30,
    policy_number: "P-1",
    day: 4,
  };
  const otherKeys = Object.keys(en)
    .filter((key) => key.startsWith("taskGen."))
    .map((key) => key.slice("taskGen.".length))
    .filter((key) => !BATCH_DUTY_KEYS.has(key));

  it("covers the rest of the duty catalog", () => {
    expect(otherKeys.length).toBeGreaterThan(20);
    expect(otherKeys).toContain("kidding_watch");
    expect(otherKeys).toContain("insurance_renewal");
  });

  it.each(otherKeys)("%s never gains a batch label, even with batch ids in its payload", (key) => {
    const duty = { title: "fallback", title_key: key, title_args: ARGS, purchase_batch_id: 12 };
    for (const language of LANGUAGES) {
      const rendered = resolveTaskTitle(duty, language);
      expect(rendered, `${language}: ${rendered}`).not.toMatch(ANY_LABEL);
    }
  });

  it("leaves a legacy row with no title key exactly as stored", () => {
    // Pre-title-key rows keep the backend's own prefix (old rows may carry
    // '[<supplier> #id]'); the resolver must not add a second one.
    for (const title of ["[Batch #3] Day 4: deworm — old text", "[Sharma #3] Day 4: deworm — old text"]) {
      for (const language of LANGUAGES) {
        expect(resolveTaskTitle({ title, title_key: null, title_args: {}, purchase_batch_id: 3 }, language)).toBe(
          title,
        );
      }
    }
  });
});

describe("the batch label template", () => {
  it("uses each placeholder exactly once in both catalogs", () => {
    const key: MessageKey = "tasks.batchDutyTitle";
    for (const template of [en[key], te[key]]) {
      expect(template).toBeDefined();
      expect(template?.match(/\{batch_id\}/g)).toHaveLength(1);
      expect(template?.match(/\{title\}/g)).toHaveLength(1);
      // The label leads, so a truncated row still shows the batch.
      expect(template?.indexOf("{batch_id}")).toBeLessThan(template?.indexOf("{title}") ?? -1);
    }
  });

  it("names the batch with the same Telugu word the batch pages and the health log use", () => {
    const rendered = resolveTaskTitle(taskOut(12, "2030-01-01", PROTOCOL[4]), "te");
    expect(rendered).toContain(translate("te", "health.log.batchTarget", { id: 12 }));
    expect(rendered).toContain(translate("te", "purchases.detail.title", { id: 12 }));
  });
});
