/**
 * herd-round-deferrals-and-spacing (F5): the owed-doses rounds and the vet's
 * fitness review read in the worker's language, their dates, vaccine names
 * and parts localized; an unknown key falls back to the server's English.
 */

import { describe, expect, it } from "vitest";

import { formatDate } from "@/lib/format";
import te from "@/lib/i18n/te";
import { programmeLabel, resolveTaskTitle } from "@/lib/task-title";

const ET = "Enterotoxaemia (ET)";
const TT = "Tetanus (TT)";

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

function owed(components: string[], session: string, part = 1) {
  return {
    title_key: "owed_vaccine_dose_session",
    title_args: { session, components, animal_ids: [4, 5], part, due_date: session, festival: null },
    title: `Owed ${components.join(", ")} doses (${session}) — listed animals only: …`,
  };
}

describe("the owed-doses round's title", () => {
  // herd-round-deferrals-and-spacing matrix: HRDS-F5
  it("names the vaccines and the session day, in English and Telugu", () => {
    const ppr = owed(["PPR"], "2027-03-15");
    expect(resolveTaskTitle(ppr, "en")).toBe(
      `Owed PPR doses (${formatDate("2027-03-15", "en")}) — listed animals only: each was left out of `
        + "an earlier vaccination and is due now; check each goat before dosing",
    );
    expect(resolveTaskTitle(ppr, "te")).toBe(
      fill(te["taskGen.owed_vaccine_dose_session"] ?? "", {
        components: programmeLabel("PPR", "te"),
        session: formatDate("2027-03-15", "te"),
      }),
    );
    // The animal ids are never printed.
    expect(resolveTaskTitle(ppr, "en")).not.toContain("4, 5");
  });

  it("names a combined ET + TT group, and a later part of a long session", () => {
    const clostridial = owed([ET, TT], "2027-03-01");
    expect(resolveTaskTitle(clostridial, "en")).toContain(
      `Owed ${programmeLabel(ET, "en")}, ${programmeLabel(TT, "en")} doses`,
    );
    expect(resolveTaskTitle(clostridial, "te")).toContain(
      `${programmeLabel(ET, "te")}, ${programmeLabel(TT, "te")}`,
    );
    const second = owed(["FMD"], "2027-03-15", 2);
    expect(resolveTaskTitle(second, "en")).toContain(`(${formatDate("2027-03-15", "en")}, part 2)`);
    expect(resolveTaskTitle(second, "te")).toContain("భాగం 2");
  });
});

describe("the vet's fitness review title", () => {
  it("names the goat, the count and the vaccines, in both languages", () => {
    const review = {
      title_key: "vaccine_fitness_vet_review",
      title_args: { tag: "DOE-7", count: 2, programmes: ["PPR", "Goat Pox"], since: "2026-12-01", signs: ["ILL"] },
      title: "Vet: examine DOE-7 — failed the vaccination fitness check 2 times (PPR, Goat Pox); …",
    };
    expect(resolveTaskTitle(review, "en")).toBe(
      "Vet: examine DOE-7 — failed the vaccination fitness check 2 times (PPR, "
        + `${programmeLabel("Goat Pox", "en")}); record a deworming or treatment from this duty, or keep her waiting`,
    );
    const telugu = resolveTaskTitle(review, "te");
    expect(telugu).toContain("DOE-7");
    expect(telugu).toContain(programmeLabel("Goat Pox", "te"));
    expect(telugu).not.toContain("Vet: examine");
  });

  it("falls back to the server's English for a key this client does not know", () => {
    expect(resolveTaskTitle({ title_key: "owed_something_new", title_args: {}, title: "Server title" }, "te"))
      .toBe("Server title");
  });
});

describe("an owed session issued in parts (repair 1, O-PARTS)", () => {
  // herd-round-deferrals-and-spacing matrix: HRDS-F5-PARTS
  it("names part 1 and part 2 of a two-part session, and no part for an older single part", () => {
    for (const language of ["en", "te"] as const) {
      const first = resolveTaskTitle(
        { ...owed(["FMD"], "2027-03-15", 1), title_args: { ...owed(["FMD"], "2027-03-15", 1).title_args, parts: 2 } },
        language,
      );
      const second = resolveTaskTitle(
        { ...owed(["FMD"], "2027-03-15", 2), title_args: { ...owed(["FMD"], "2027-03-15", 2).title_args, parts: 2 } },
        language,
      );
      const old = resolveTaskTitle(owed(["FMD"], "2027-03-15", 1), language);
      const part = (number: number) =>
        language === "en" ? `part ${number}` : fill(te["taskGen.owed_vaccine_dose_session_part"] ?? "", {
          components: programmeLabel("FMD", "te"), session: formatDate("2027-03-15", "te"), part: number,
        });
      expect(first).toContain(part(1));
      expect(second).toContain(part(2));
      expect(old).not.toContain(language === "en" ? "part 1" : part(1));
    }
  });
});
