/**
 * quarantine-v2 round B: an independent tester's story (verification round 8).
 *
 * One quarantine shed, told by the server: ticks on the first load, a kid left out
 * as too young, a herd goat isolated beside them, the dip given over two days, the
 * ticks alive a week later, the dip given again in two sets, and a second load with
 * an itchy goat. Each payload below was read from GET /api/tasks at that moment.
 *
 * At every one of them the crew's text, in English and in Telugu, asks for exactly
 * the goats still to be treated: it names them, or says every goat in the shed and
 * names whoever is left out; a goat already treated or left out is never among
 * those it asks for; and it says which drug the ticks survived and which to use.
 */

import { describe, expect, it } from "vitest";

import { translate, type Language } from "./i18n";
import type { MessageKey } from "./i18n/en";
import { resolveTaskTitle, type TaskTitleSource } from "./task-title";

const TAG: Readonly<Record<number, string>> = {
  66: "B15-01",
  67: "B15-02",
  68: "B15-03",
  69: "B15-04",
  70: "B15-05",
  71: "B15-06",
  72: "HOME-1",
  73: "B16-01",
  74: "B16-02",
};
const KID = 71;
const HERD_GOAT = 72;
const TOO_YOUNG = [{ on: "2027-03-01", tag: TAG[KID], reason: "Too young", animal_id: KID }];
const FAILED = { next: "AMITRAZ", failed: ["deltamethrin"], failed_on: "2027-03-07" };

interface Moment {
  when: string;
  key: string;
  goats: number[];
  args: Record<string, unknown>;
  /** Who is still to be treated on it. */
  asks: number[];
  /** Its words name nobody it asks for: every goat in the shed is. */
  everyGoat?: boolean;
}

const FIRST = "quarantine_skin_treatment";
const REPEAT = "quarantine_skin_repeat";
const STORY: Moment[] = [
  {
    when: "the first dip, the kid left out",
    key: FIRST,
    goats: [66, 67, 68, 69, 70, KID, HERD_GOAT],
    args: { left_out: TOO_YOUNG },
    asks: [66, 67, 68, 69, 70, HERD_GOAT],
    everyGoat: true,
  },
  {
    when: "two of them dipped as a test",
    key: FIRST,
    goats: [66, 67, 68, 69, 70, KID, HERD_GOAT],
    args: { left_out: TOO_YOUNG, some_goats: true, treated_ids: [66, 67] },
    asks: [68, 69, 70, HERD_GOAT],
  },
  {
    when: "the repeat, before the ticks are counted again",
    key: REPEAT,
    goats: [66, 67, 68, 69, 70, KID, HERD_GOAT],
    args: { left_out_before: TOO_YOUNG },
    asks: [66, 67, 68, 69, 70, KID, HERD_GOAT],
    everyGoat: true,
  },
  {
    when: "the dip the ticks survived",
    key: FIRST,
    goats: [66, 67, 68, 69, 70, HERD_GOAT],
    args: { ...FAILED, retreat: true, some_goats: true },
    asks: [66, 67, 68, 69, 70, HERD_GOAT],
  },
  {
    when: "half of it given again",
    key: FIRST,
    goats: [66, 67, 68, 69, 70, HERD_GOAT],
    args: { ...FAILED, retreat: true, some_goats: true, treated_ids: [66, 67, 68] },
    asks: [69, 70, HERD_GOAT],
  },
  {
    when: "only the herd goat is left: a duty of her own",
    key: FIRST,
    goats: [HERD_GOAT],
    args: { ...FAILED, retreat: true, tag: TAG[HERD_GOAT] },
    asks: [HERD_GOAT],
  },
  {
    when: "the repeat after it, which asks about the kid again",
    key: REPEAT,
    goats: [66, 67, 68, 69, 70, KID],
    args: { ...FAILED, some_goats: true, left_out_before: TOO_YOUNG },
    asks: [66, 67, 68, 69, 70, KID],
  },
  {
    when: "the second load's itchy goat, found before that",
    key: FIRST,
    goats: [KID, 73, 74],
    args: { ...FAILED, some_goats: true, left_out_before: TOO_YOUNG },
    asks: [KID, 73, 74],
  },
  {
    when: "her mange injection",
    key: "quarantine_mange_treatment",
    goats: [73],
    args: { treatment: 1 },
    asks: [73],
  },
];

function payload({ key, goats, args }: Moment): TaskTitleSource {
  return {
    title: "The server's own English title",
    title_key: key,
    status: "PENDING",
    purchase_batch_id: args.tag === undefined ? 15 : null,
    title_args: {
      ...(args.tag === undefined ? { batch_id: 15, day: 1 } : {}),
      due_date: "2027-03-07",
      animal_ids: goats,
      tags: goats.map((goat) => TAG[goat]),
      ...args,
    },
  };
}

describe.each<Language>(["en", "te"])("one shed's treatments in the crew's words (%s)", (language) => {
  const say = (key: MessageKey, params: Record<string, string> = {}) => translate(language, key, params);

  it.each(STORY)("$when", (moment) => {
    const text = resolveTaskTitle(payload(moment), language);
    expect(text).not.toMatch(/\{\w+\}|undefined|null|server's own/);
    // The words before the first clause are the order itself.
    const order = text.split(" — ")[0]!;
    for (const goat of moment.goats) {
      const named = order.includes(TAG[goat]!);
      const asked = moment.asks.includes(goat);
      expect([TAG[goat], named], text).toEqual([TAG[goat], asked && moment.everyGoat !== true]);
    }
    const out = (moment.args.left_out ?? []) as typeof TOO_YOUNG;
    if (moment.everyGoat === true && out.length > 0) {
      expect(text).toContain(say("taskGen.quarantine_leave_out", { tags: TAG[KID]! }));
    }
    if (moment.args.left_out_before !== undefined) {
      expect(text).toContain(say("taskGen.quarantine_ask_first", { tags: TAG[KID]! }));
    }
    if (moment.args.next !== undefined) {
      expect(text).toContain(say("medicine.substance.deltamethrin"));
      expect(text.toLowerCase()).toContain(say("medicine.substance.amitraz").toLowerCase());
    }
    if (language === "te") {
      expect(text).toMatch(/[\u0C00-\u0C7F]/);
      expect(text.replace(/HOME-1/g, "")).not.toMatch(/[A-Za-z]{4,}/);
    }
  });
});
