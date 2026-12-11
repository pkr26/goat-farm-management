/**
 * hfu-09 (F06, U11, critique #7): a void's catch-up duty and its lines name
 * every seeded programme in the worker's language, a combined target part
 * by part; the void's refusals are mapped; the void is idempotency-protected
 * and its preview is not.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { translate } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { isIdempotencyProtectedMutation } from "@/lib/idempotent-request";
import { mapServerError } from "@/lib/server-error-phrases";
import { programmeLabel, resolveTaskTitle } from "@/lib/task-title";

const SEEDED = [
  "FMD",
  "PPR",
  "Enterotoxaemia (ET)",
  "Haemorrhagic Septicaemia (HS)",
  "Goat Pox",
  "Black Quarter",
  "Johne's Disease",
  "Anthrax",
  "CCPP",
  "Tetanus (TT)",
  "ET + TT pre-kidding",
  "Deworming",
  "Anti-coccidial drench",
];

describe("every seeded programme has a label (U11)", () => {
  it("matches the backend seed list", () => {
    const seed = readFileSync(join(import.meta.dirname, "..", "..", "..", "backend", "app", "seed.py"), "utf8");
    const block = seed.slice(seed.indexOf("VACCINE_TEMPLATES"), seed.indexOf("FARM_INGREDIENTS"));
    for (const name of SEEDED) expect(block, name).toContain(`"${name}"`);
  });

  it.each(SEEDED.filter((name) => !["PPR", "CCPP", "FMD"].includes(name)))(
    "renders %j in Telugu",
    (name) => {
      const label = programmeLabel(name, "te");
      expect(label).not.toBe(name);
      expect(label).toMatch(/[ఀ-౿]/u);
    },
  );

  it("renders a combined target part by part, and only when every part is a programme", () => {
    expect(programmeLabel("Enterotoxaemia (ET) + Tetanus (TT)", "te")).toBe(
      "చిటుకు రోగం (ET) + ధనుర్వాతం (TT)",
    );
    expect(programmeLabel("Enterotoxaemia (ET) + Tetanus (TT)", "en")).toBe(
      "Enterotoxaemia (ET) + Tetanus (TT)",
    );
    expect(programmeLabel("PPR + Rabies", "te")).toBe("PPR + Rabies");
  });
});

describe("the catch-up duty's title (F06)", () => {
  it.each([
    [["Enterotoxaemia (ET)", "Tetanus (TT)"], "చిటుకు రోగం (ET), ధనుర్వాతం (TT)"],
    [["ET + TT pre-kidding"], "ప్రసూతికి ముందు ET+TT టీకా"],
    [["Anthrax"], "దొమ్మ రోగం (ఆంత్రాక్స్)"],
  ])("renders %j in Telugu with no English programme", (components, expected) => {
    const task = {
      title: "Catch-up after a voided record: x — listed animals only",
      title_key: "health_record_void_catch_up_round",
      title_args: { components, animal_ids: [3], due_date: "2026-12-10" },
    };
    const title = resolveTaskTitle(task, "te");
    expect(title).toContain(expected);
    expect(title).not.toContain("Catch-up after");
    expect(resolveTaskTitle(task, "en")).toContain("Catch-up after a voided record:");
  });
});

describe("the void's refusals and its key (F06)", () => {
  it.each([
    ["Voiding this record lifts a medicine withdrawal; confirm it to continue", 409, "serverErrors.withdrawalVoidAck"],
    ["Health record is already voided", 409, "serverErrors.healthAlreadyVoided"],
    ["Only the farm owner can void this health record", 403, "serverErrors.healthVoidOwnerOnly"],
  ] as const)("maps %j", (detail, status, key) => {
    for (const language of ["en", "te"] as const) {
      const t = (k: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
        translate(language, k, vars);
      expect(mapServerError(t, detail, status, "LIFECYCLE_CONFLICT")).toBe(translate(language, key));
    }
    expect(en[key]).toBeTruthy();
    expect(te[key]).toBeTruthy();
  });

  it("protects the void and leaves its preview unprotected", () => {
    expect(isIdempotencyProtectedMutation("/api/health/events/41/void", "POST")).toBe(true);
    expect(isIdempotencyProtectedMutation("/api/health/events/41/void-preview", "POST")).toBe(false);
  });
});
