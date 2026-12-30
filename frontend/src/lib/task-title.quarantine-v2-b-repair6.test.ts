/**
 * quarantine-v2 round B, repair 6: the shed's skin treatment names the goats
 * left out of it, and those left out of the treatment before it.
 *
 * A duty "for every goat in the quarantine shed" that a manager left one out of
 * must not send the crew to dip her: its text says who (R58). The repeat asks
 * about her again, and its text says to ask first. A duty that names its goats
 * drops the ones left out of it from the names. The payloads are the server's.
 */

import { describe, expect, it } from "vitest";

import { resolveTaskTitle, type TaskTitleSource } from "./task-title";

const OUT = { on: "2027-03-01", tag: "B1-01", by_id: 1, reason: "Too young", animal_id: 1 };
const PUT_OFF = { ...OUT, tag: "B1-02", animal_id: 2, reason: "Too weak", again_on: "2027-03-04" };
const BEFORE = { on: "2027-03-01", tag: "B1-01", reason: "Too young", animal_id: 1 };

function duty(key: string, args: Record<string, unknown>): TaskTitleSource {
  return {
    title: "[Batch #1] the server's English",
    title_key: key,
    title_args: {
      batch_id: 1,
      day: 1,
      due_date: "2027-03-01",
      animal_ids: [1, 2, 3, 4],
      tags: ["B1-01", "B1-02", "B1-03", "B1-04"],
      sources: ["inspection:1"],
      treat_from: "2027-03-01",
      ...args,
    },
  } as TaskTitleSource;
}

const both = (source: TaskTitleSource) => [resolveTaskTitle(source, "en"), resolveTaskTitle(source, "te")];

describe("repair 6: a duty for every goat in the shed", () => {
  it.each(["quarantine_skin_treatment", "quarantine_skin_repeat"])("%s names who is left out of it", (key) => {
    const plain = both(duty(key, {}));
    const [english, telugu] = both(duty(key, { left_out: [OUT] }));
    expect(english).toBe(`${plain[0]} — leave out: B1-01`);
    expect(telugu).toBe(`${plain[1]} — వీటిని వదిలేయండి: B1-01`);
    expect(english).toContain("every goat");
  });

  it("names nobody who is only put off to a day (she has a duty of her own)", () => {
    const plain = both(duty("quarantine_skin_treatment", {}));
    expect(both(duty("quarantine_skin_treatment", { left_out: [PUT_OFF] }))).toEqual(plain);
  });

  it("the repeat says whom to ask the manager about, beside those left out of it", () => {
    const plain = both(duty("quarantine_skin_repeat", {}));
    const second = { ...BEFORE, tag: "B1-02", animal_id: 2 };
    expect(both(duty("quarantine_skin_repeat", { left_out_before: [BEFORE, second] }))).toEqual([
      `${plain[0]} — left out last time, ask the manager first: B1-01, B1-02`,
      `${plain[1]} — గతసారి వదిలేశారు, ముందు మేనేజర్‌ను అడగండి: B1-01, B1-02`,
    ]);
    expect(both(duty("quarantine_skin_repeat", { left_out: [OUT], left_out_before: [second] }))).toEqual([
      `${plain[0]} — leave out: B1-01 — left out last time, ask the manager first: B1-02`,
      `${plain[1]} — వీటిని వదిలేయండి: B1-01 — గతసారి వదిలేశారు, ముందు మేనేజర్‌ను అడగండి: B1-02`,
    ]);
  });
});

describe("repair 6: a duty that names its goats", () => {
  it("names only the goats still to be treated", () => {
    const args = { some_goats: true, animal_ids: [1, 3, 4], tags: ["B1-01", "B1-03", "B1-04"] };
    for (const text of both(duty("quarantine_skin_treatment", { ...args, left_out: [OUT, PUT_OFF] }))) {
      expect(text.endsWith(": B1-03, B1-04"), text).toBe(true);
      expect(text).not.toContain("B1-01");
      expect(text).not.toContain("B1-02");
    }
  });

  it("says so once every goat of it was left out: it closed at that moment (repair 7)", () => {
    const one = { some_goats: true, animal_ids: [1], tags: ["B1-01"], left_out: [OUT], closure: "left_out" };
    const [english, telugu] = both(duty("quarantine_skin_treatment", one));
    expect(english).toMatch(/: B1-01 — leave out: B1-01$/);
    expect(telugu).toMatch(/: B1-01 — వీటిని వదిలేయండి: B1-01$/);
  });

  it("asks first about the one left out of the treatment before it", () => {
    const args = { some_goats: true, animal_ids: [1, 3], tags: ["B1-01", "B1-03"] };
    const [english, telugu] = both(duty("quarantine_skin_repeat", { ...args, left_out_before: [BEFORE] }));
    expect(english).toMatch(/: B1-01, B1-03 — left out last time, ask the manager first: B1-01$/);
    expect(telugu).toMatch(/: B1-01, B1-03 — గతసారి వదిలేశారు, ముందు మేనేజర్‌ను అడగండి: B1-01$/);
  });

  it("drops a goat left out of the late goats' repeat and of a mange treatment", () => {
    for (const key of ["quarantine_skin_repeat_late", "quarantine_mange_treatment"]) {
      const [english] = both(
        duty(key, { animal_ids: [1, 3], tags: ["B1-01", "B1-03"], left_out: [OUT] }),
      );
      expect(english!.endsWith(": B1-03"), english).toBe(true);
    }
  });
});

describe("repair 6: a malformed payload", () => {
  it("never breaks the title", () => {
    const plain = both(duty("quarantine_skin_repeat", {}));
    for (const raw of [null, "B1-01", [null, 3, { tag: "x" }], {}]) {
      expect(both(duty("quarantine_skin_repeat", { left_out: raw, left_out_before: raw }))).toEqual(plain);
    }
    expect(resolveTaskTitle(duty("quarantine_skin_repeat", { left_out: [{ animal_id: 9 }] }), "en")).toBe(
      `${plain[0]} — leave out: #9`,
    );
  });
});
