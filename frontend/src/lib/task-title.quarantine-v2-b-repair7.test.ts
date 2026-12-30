/**
 * quarantine-v2 round B, repair 7: the words of the quarantine's treatment duties
 * once somebody left a goat out, some goats are treated, or the ticks survived.
 *
 * Whatever the duty (the shed's skin treatments, a mange injection, tick fever, or
 * the tick re-treat of a pen), its text on the duties page and on the worker
 * tablet never asks for a goat that was left out of it, or treated on it already.
 * A treatment the ticks survived is asked again by the same duty, and says which
 * drug failed and which to use. The payloads are the server's.
 */

import { describe, expect, it } from "vitest";

import { formatDate } from "./format";
import { resolveTaskTitle, type TaskTitleSource } from "./task-title";

const TAGS = ["B1-01", "B1-02", "B1-03", "B1-04"];
const out = (id: number, more: Record<string, unknown> = {}) => ({
  on: "2027-03-01",
  tag: TAGS[id - 1],
  by_id: 1,
  reason: "Too young",
  animal_id: id,
  ...more,
});
const SURVIVED = { failed: ["deltamethrin"], failed_on: "2027-03-06", next: "AMITRAZ" };
const ALIVE = { ...SURVIVED, retreat: true };

function duty(key: string, args: Record<string, unknown>, status = "PENDING"): TaskTitleSource {
  return {
    title: "[Batch #1] the server's English",
    title_key: key,
    status,
    title_args: {
      batch_id: 1,
      day: 1,
      due_date: "2027-03-01",
      animal_ids: [1, 2, 3, 4],
      tags: TAGS,
      sources: ["inspection:1"],
      treat_from: "2027-03-01",
      ...args,
    },
  } as TaskTitleSource;
}

const both = (source: TaskTitleSource) => [resolveTaskTitle(source, "en"), resolveTaskTitle(source, "te")];
/** The tags a title still asks for: those before its first clause. */
const asked = (title: string) => TAGS.filter((tag) => title.split(" — ")[0]!.includes(tag));

const NAMED_KEYS = [
  "quarantine_skin_repeat_late",
  "quarantine_mange_treatment",
  "quarantine_mange_repeat",
  "quarantine_tick_fever_treatment",
];
const SHED_KEYS = ["quarantine_skin_treatment", "quarantine_skin_repeat"];

describe("repair 7: a goat left out", () => {
  it.each([...NAMED_KEYS, ...SHED_KEYS])("%s never asks for her, and says so once nobody else is left", (key) => {
    const some = SHED_KEYS.includes(key) ? { some_goats: true } : {};
    for (const title of both(duty(key, { ...some, left_out: [out(2)] }))) {
      expect(asked(title), title).toEqual(["B1-01", "B1-03", "B1-04"]);
    }
    const alone = { ...some, animal_ids: [2], tags: ["B1-02"], left_out: [out(2)], closure: "left_out" };
    const [english, telugu] = both(duty(key, alone, "SKIPPED"));
    expect(english).toMatch(/ — leave out: B1-02$/);
    expect(telugu).toMatch(/ — వీటిని వదిలేయండి: B1-02$/);
  });

  it("a duty of one goat outside any batch says it too", () => {
    const own = { tag: "HOME-1", animal_ids: [9], tags: ["HOME-1"], left_out: [out(1, { animal_id: 9, tag: "HOME-1" })] };
    const [english, telugu] = both(duty("quarantine_skin_treatment", own, "SKIPPED"));
    expect(english).toMatch(/treat HOME-1 .* — leave out: HOME-1$/);
    expect(telugu).toMatch(/HOME-1.* — వీటిని వదిలేయండి: HOME-1$/);
  });

  it("a tick re-treat of a pen names who stays out of it", () => {
    const retreat = (more: Record<string, unknown>) =>
      ({
        title: "Re-treat BREEDING for ticks now",
        title_key: "tick_retreat",
        status: "PENDING",
        title_args: { failed: ["deltamethrin"], date: "2027-03-06", next: "AMITRAZ", check_id: 3, bucket: "BREEDING", ...more },
      }) as TaskTitleSource;
    const plain = both(retreat({}));
    expect(both(retreat({ left_out: [out(3), out(4, { again_on: "2027-03-09" })] }))).toEqual([
      `${plain[0]} — leave out: B1-03, B1-04`,
      `${plain[1]} — వీటిని వదిలేయండి: B1-03, B1-04`,
    ]);
    expect(plain[0]).toContain("amitraz");
    // A batch whose does all left for a kidding pen: no pen's form lists them.
    const batch = both(retreat({ bucket: undefined, batch: 4 }));
    expect(both(retreat({ bucket: undefined, batch: 4, released: true, left_out: [out(3)] }))).toEqual([
      `${batch[0]} — leave out: B1-03`,
      `${batch[1]} — వీటిని వదిలేయండి: B1-03`,
    ]);
  });
});

describe("repair 7: a goat treated on it already", () => {
  it.each([...NAMED_KEYS, ...SHED_KEYS])("%s asks only for the others", (key) => {
    const some = SHED_KEYS.includes(key) ? { some_goats: true } : {};
    for (const title of both(duty(key, { ...some, treated_ids: [1, 3], left_out: [out(4)] }))) {
      expect(asked(title), title).toEqual(["B1-02"]);
    }
  });

  it("with every goat of it recorded, only its Done is missing", () => {
    const done = { treated_ids: [1, 2, 3], left_out: [out(4)] };
    const [english, telugu] = both(duty("quarantine_skin_treatment", done));
    expect(english).toMatch(/ — leave out: B1-04 — every goat is recorded: tap Done$/);
    expect(telugu).toMatch(/ — వీటిని వదిలేయండి: B1-04 — ప్రతి మేకా నమోదైంది: పూర్తయింది నొక్కండి$/);
    for (const title of both(duty("quarantine_skin_treatment", done, "DONE"))) {
      expect(title).not.toMatch(/tap Done|పూర్తయింది నొక్కండి/);
    }
  });
});

describe("repair 7: the ticks survived the drug", () => {
  it.each(SHED_KEYS)("%s asked again says which drug failed, when, and which to use", (key) => {
    const [english, telugu] = both(duty(key, ALIVE));
    expect(english).toBe(
      `[Batch #1] Ticks survived Deltamethrin (counted ${formatDate("2027-03-06", "en")}): treat every goat in the `
        + "quarantine shed again, with amitraz by its label (late-pregnant does: spot treatment only). Dip 5 to 10 "
        + "goats first, the rest the next day; record it as a treatment",
    );
    expect(telugu).toContain(formatDate("2027-03-06", "te"));
    expect(telugu).toMatch(/గోమార్లు చావలేదు.*మళ్లీ మందు వేయండి/);
    for (const title of both(duty(key, { ...ALIVE, some_goats: true, left_out: [out(2)] }))) {
      expect(asked(title), title).toEqual(["B1-01", "B1-03", "B1-04"]);
    }
    for (const title of both(duty(key, { ...ALIVE, left_out: [out(2)] }))) {
      expect(title).toMatch(/ — (leave out|వీటిని వదిలేయండి): B1-02$/);
    }
  });

  it("asks one goat outside any batch by her tag", () => {
    for (const title of both(duty("quarantine_skin_treatment", { ...ALIVE, tag: "HOME-1", animal_ids: [9], tags: ["HOME-1"] }))) {
      expect(title).toContain("HOME-1");
      expect(title).not.toContain("{");
    }
  });

  it.each([...SHED_KEYS, "quarantine_skin_repeat_late"])("%s of later goats names the farm's next drug", (key) => {
    const plain = both(duty(key, {}));
    const [english, telugu] = both(duty(key, SURVIVED));
    expect(english).toBe(`${plain[0]} — ticks survived Deltamethrin here (${formatDate("2027-03-06", "en")}): use amitraz`);
    expect(telugu!.startsWith(`${plain[1]} — `), telugu).toBe(true);
    expect(both(duty(key, { ...SURVIVED, next: "VET" }))[0]).toMatch(/: use the drug the vet names$/);
  });

  it("never breaks on a payload it cannot read", () => {
    const plain = both(duty("quarantine_skin_repeat", {}));
    for (const bad of [{ failed: "deltamethrin" }, { failed_on: "soon" }, { next: "NEEM" }, { failed: [3] }]) {
      expect(both(duty("quarantine_skin_repeat", { ...SURVIVED, ...bad }))).toEqual(plain);
      expect(both(duty("quarantine_skin_repeat", { ...ALIVE, ...bad }))[0]).toBe("[Batch #1] the server's English");
    }
  });
});
