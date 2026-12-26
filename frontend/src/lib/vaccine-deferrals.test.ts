/**
 * herd-round-deferrals-and-spacing: the words of the one deferral rule.
 *
 * - every DeferralReason the backend persists (models/enums.py) has its
 *   'Before you vaccinate' bullet and its own deferralText sentence, so a new
 *   reason cannot ship without crew text (R16);
 * - every bullet stands for at least one reason (one list of reasons);
 * - the FitnessSign and ExclusionKind codes match the backend's;
 * - deferralText, owedText and deferralLine read the server's detail.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import type { VaccineDeferralOut } from "@/api/generated/models";
import { translate } from "@/lib/i18n";
import { programmeLabel } from "@/lib/task-title";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";

import {
  DEFERRAL_REASONS,
  EXCLUSION_KINDS,
  EXCLUSION_KIND_LABEL,
  FITNESS_SIGNS,
  FITNESS_SIGN_LABEL,
  REASON_BULLET,
  REASON_BULLETS,
  deferralLine,
  deferralText,
  deferralsByAnimal,
  fitnessMarkId,
  owedText,
} from "./vaccine-deferrals";

const ENUMS = readFileSync(
  join(process.cwd(), "..", "backend", "app", "models", "enums.py"),
  "utf8",
);

function backendEnum(name: string): string[] {
  const body = ENUMS.split(`class ${name}(`)[1]?.split(/\nclass |\n\n\n/)[0];
  if (!body) throw new Error(`${name} not found in backend models/enums.py`);
  return [...body.matchAll(/^\s+([A-Z][A-Z0-9_]*)\s*=\s*"([A-Z0-9_]+)"/gm)].map((match) => match[2]!);
}

const t = (key: Parameters<typeof translate>[1], args?: Record<string, string | number>) =>
  translate("en", key, args);

function deferral(reason: string, overrides: Partial<VaccineDeferralOut> = {}): VaccineDeferralOut {
  return {
    animal_id: 7,
    animal_tag: "D-7",
    programme: "FMD",
    reason,
    give_from: null,
    give_from_estimated: false,
    stored: false,
    deferred_on: null,
    detail: {},
    ...overrides,
  };
}

describe("the deferral reasons' words", () => {
  it("lists exactly the backend's DeferralReason codes, in the rule's order", () => {
    expect([...DEFERRAL_REASONS]).toEqual(backendEnum("DeferralReason"));
  });

  it("gives every reason a step-1 bullet, and every bullet a reason", () => {
    for (const reason of DEFERRAL_REASONS) {
      expect(REASON_BULLETS, reason).toContain(REASON_BULLET[reason]);
    }
    for (const bullet of REASON_BULLETS) {
      expect(Object.values(REASON_BULLET), bullet).toContain(bullet);
    }
    expect(new Set(REASON_BULLETS).size).toBe(REASON_BULLETS.length);
  });

  it("gives every reason its own sentence, never the unknown line, in both languages", () => {
    const unknown = translate("en", "health.deferral.unknown", { reason: "X" }).split("(")[0]!;
    for (const reason of DEFERRAL_REASONS) {
      const text = deferralText(deferral(reason), t, "en");
      expect(text, reason).not.toContain(unknown.trim());
      expect(text.length, reason).toBeGreaterThan(10);
    }
    // A reason a newer server sends reads as the generic line.
    expect(deferralText(deferral("SOMETHING_NEW"), t, "en")).toBe(
      "Left out of this vaccine today (SOMETHING_NEW)",
    );
    for (const key of [...REASON_BULLETS, "health.deferral.line"] as const) {
      expect((te as Record<string, string>)[key], key).toBeTruthy();
      expect((en as Record<string, string>)[key], key).toBeTruthy();
    }
  });

  it("matches the backend's FitnessSign and ExclusionKind codes", () => {
    expect([...FITNESS_SIGNS]).toEqual(backendEnum("FitnessSign"));
    for (const sign of FITNESS_SIGNS) expect(en[FITNESS_SIGN_LABEL[sign]], sign).toBeTruthy();
    const kinds = backendEnum("ExclusionKind");
    expect(Object.keys(EXCLUSION_KIND_LABEL).sort()).toEqual([...kinds].sort());
    // A person chooses every kind but the one a departure writes.
    expect([...EXCLUSION_KINDS]).toEqual(kinds.filter((kind) => kind !== "LEFT_THE_HERD"));
  });
});

describe("a deferral's line", () => {
  it("reads the detail the server sends", () => {
    expect(
      deferralText(
        deferral("DISEASE_HOLD", { detail: { disease: "PPR", since: "2026-12-20" } }),
        t,
        "en",
      ),
    ).toContain("Disease hold (suspected PPR) since");
    expect(deferralText(deferral("DISEASE_HOLD", { detail: { variant: "in_contact" } }), t, "en")).toBe(
      en["health.deferral.inContact"],
    );
    expect(deferralText(deferral("PPR_LATE_PREGNANCY", { detail: { gestation_day: 96 } }), t, "en")).toBe(
      "Day 96 of her pregnancy: no PPR from day 90",
    );
    expect(
      deferralText(deferral("FMD_CLOSTRIDIAL_SPACING", { detail: { variant: "listed", due: "2026-12-24" } }), t, "en"),
    ).toContain("An ET or tetanus dose is due for her");
    expect(
      deferralText(
        deferral("FITNESS", { detail: { marked_on: "2026-12-20", signs: ["FEVER", "ILL", "BOGUS"] } }),
        t,
        "en",
      ),
    ).toContain("(Fever (40.0 °C or more), Dull or sick)");
    expect(
      deferralText(deferral("LIVE_VACCINE_POSSIBLE_PREGNANCY", { programme: null }), t, "en"),
    ).toBe(en["health.deferral.livePossibleUnnamed"]);
  });

  it("says from when the dose is owed, estimated or not", () => {
    expect(owedText(deferral("QUIET_PERIOD"), t, "en")).toBe("owed once the reason ends");
    expect(owedText(deferral("QUIET_PERIOD", { give_from: "2027-01-01" }), t, "en")).toMatch(/^owed from /);
    expect(
      owedText(deferral("QUIET_PERIOD", { give_from: "2027-01-01", give_from_estimated: true }), t, "en"),
    ).toMatch(/^owed from about /);
  });

  it("names the goat and the vaccine, and groups a review's rows by goat", () => {
    const line = deferralLine(deferral("MARKET_READY_FMD", { give_from: "2027-02-01" }), t, "en");
    expect(line.startsWith("D-7 (FMD): Market-ready")).toBe(true);
    expect(deferralLine(deferral("DISEASE_HOLD", { programme: null }), t, "en")).toContain("(any vaccine)");
    const grouped = deferralsByAnimal([
      deferral("QUIET_PERIOD", { animal_id: 1 }),
      deferral("FITNESS", { animal_id: 2 }),
      deferral("QUIET_PERIOD", { animal_id: 1, programme: "PPR" }),
    ]);
    expect([...grouped.keys()]).toEqual([1, 2]);
    expect(grouped.get(1)).toHaveLength(2);
  });

  it("finds a Not-fit mark's id only on a FITNESS deferral", () => {
    expect(fitnessMarkId(deferral("FITNESS", { detail: { mark_id: 41 } }))).toBe(41);
    expect(fitnessMarkId(deferral("QUIET_PERIOD", { detail: { mark_id: 41 } }))).toBeNull();
    expect(fitnessMarkId(deferral("FITNESS"))).toBeNull();
  });
});

describe("the live-vaccine line names its vaccine (repair 1)", () => {
  // herd-round-deferrals-and-spacing matrix: HRDS-F1-ANTHRAX
  it("names goat pox or anthrax, and keeps the unnamed line, in English and Telugu", () => {
    const teT = (key: Parameters<typeof translate>[1], args?: Record<string, string | number>) =>
      translate("te", key, args);
    for (const [words, translateFn, language] of [[en, t, "en"], [te, teT, "te"]] as const) {
      const goatPox = deferralText(deferral("LIVE_VACCINE_POSSIBLE_PREGNANCY", { programme: "Goat Pox" }), translateFn, language);
      const anthrax = deferralText(deferral("LIVE_VACCINE_POSSIBLE_PREGNANCY", { programme: "Anthrax" }), translateFn, language);
      const unnamed = deferralText(deferral("LIVE_VACCINE_POSSIBLE_PREGNANCY", { programme: null }), translateFn, language);
      expect(goatPox).toContain(programmeLabel("Goat Pox", language));
      expect(anthrax).toContain(programmeLabel("Anthrax", language));
      expect(anthrax).not.toContain(programmeLabel("Goat Pox", language));
      expect(unnamed).toBe(words["health.deferral.livePossibleUnnamed"]);
    }
    expect(te["health.deferral.livePossible"]).toContain("{programme}");
  });
});
