/**
 * ui-bug-09, independent tests (tester): the capabilities parser, the PIN
 * helpers, the PIN_LENGTH refusal sentence and the cluster's catalog strings.
 *
 * What the implementer's tests leave out: an array or extra fields where the
 * object belongs, numbers posing as booleans, a single-length server shorter
 * than twelve, a server range narrower than 4–12, the generator's digit
 * spread, a PIN_LENGTH answer whose lengths are out of range or reversed, a
 * non-ApiError carrying the disabled code, and the exact strings the spec
 * names in both catalogs.
 */

import { describe, expect, it } from "vitest";

import type { PermissionsOut } from "@/api/generated/models";
import { ApiError } from "@/lib/api-client";
import { capabilitiesFrom, isFeatureDisabledError, UNKNOWN_CAPABILITIES } from "@/lib/capabilities";
import { translate, type TFn } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";
import { generateWorkerPin, pinLengthMessage, pinLengthRule, workerPinPattern } from "@/lib/worker-pin";

const en: TFn = (key, vars) => translate("en", key, vars);
const te: TFn = (key, vars) => translate("te", key, vars);

const GOOD = {
  screening: false,
  sms: true,
  worker_roster: false,
  worker_pin_min_length: 12,
  worker_pin_max_length: 12,
};

function answer(capabilities: unknown): PermissionsOut {
  return { is_owner: false, permissions: ["tasks.view"], capabilities } as unknown as PermissionsOut;
}

describe("capabilitiesFrom (independent)", () => {
  it("reads production's answer: a single 12-digit length", () => {
    expect(capabilitiesFrom(answer(GOOD))).toEqual({
      known: true,
      screening: false,
      sms: true,
      workerRoster: false,
      pinMinLength: 12,
      pinMaxLength: 12,
    });
  });

  it("ignores fields it does not know", () => {
    expect(capabilitiesFrom(answer({ ...GOOD, planner: true })).known).toBe(true);
  });

  it.each([
    ["an array", [GOOD]],
    ["a string", "screening"],
    ["numbers posing as booleans", { ...GOOD, screening: 1, sms: 0 }],
    ["a missing roster flag", { ...GOOD, worker_roster: undefined }],
    ["a length given as a string", { ...GOOD, worker_pin_min_length: "12" }],
    ["a length of NaN", { ...GOOD, worker_pin_max_length: Number.NaN }],
    ["a missing maximum", { ...GOOD, worker_pin_max_length: undefined }],
  ])("fails closed on %s", (_label, capabilities) => {
    expect(capabilitiesFrom(answer(capabilities))).toBe(UNKNOWN_CAPABILITIES);
  });

  it("accepts any well-formed range inside 4–12, single lengths included", () => {
    const four = capabilitiesFrom(answer({ ...GOOD, worker_pin_min_length: 4, worker_pin_max_length: 4 }));
    expect([four.pinMinLength, four.pinMaxLength]).toEqual([4, 4]);
    const narrow = capabilitiesFrom(answer({ ...GOOD, worker_pin_min_length: 6, worker_pin_max_length: 8 }));
    expect(pinLengthRule(narrow)).toEqual({ min: 6, max: 8 });
    expect(workerPinPattern(pinLengthRule(narrow)).test("123456789")).toBe(false);
    expect(workerPinPattern(pinLengthRule(narrow)).test("12345678")).toBe(true);
  });

  it("is frozen while unknown, so no caller can switch a feature on by accident", () => {
    expect(Object.isFrozen(UNKNOWN_CAPABILITIES)).toBe(true);
    expect(UNKNOWN_CAPABILITIES.screening || UNKNOWN_CAPABILITIES.sms || UNKNOWN_CAPABILITIES.workerRoster).toBe(false);
  });
});

describe("the PIN helpers (independent)", () => {
  it("states a single length below twelve as exact, in both languages", () => {
    expect(pinLengthMessage(en, { min: 6, max: 6 })).toBe("The PIN must be exactly 6 digits");
    expect(pinLengthMessage(te, { min: 6, max: 6 })).toBe("పిన్ సరిగ్గా 6 అంకెలు ఉండాలి");
    expect(pinLengthMessage(te, { min: 4, max: 12 })).toBe("పిన్ కోసం 4–12 అంకెలు వాడండి");
  });

  it("refuses Telugu and other non-ASCII digits, as the server's ^[0-9]+$ does", () => {
    const rule = workerPinPattern({ min: 4, max: 12 });
    expect(rule.test("౧౨౩౪")).toBe(false);
    expect(rule.test("١٢٣٤")).toBe(false);
    expect(rule.test("1234\n")).toBe(false);
  });

  it("spreads every digit over many draws and never returns another length", () => {
    const seen = new Map<string, number>();
    for (let draw = 0; draw < 400; draw += 1) {
      const pin = generateWorkerPin(12);
      expect(pin).toMatch(/^[0-9]{12}$/);
      for (const digit of pin) seen.set(digit, (seen.get(digit) ?? 0) + 1);
    }
    expect([...seen.keys()].sort()).toEqual(["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"]);
    // 4,800 digits: each of ten expects 480 (σ ≈ 21). The band sits near ±6σ,
    // so a fair generator never trips it, while a stuck or narrowed one (a
    // digit that never or almost always appears) does.
    for (const count of seen.values()) {
      expect(count).toBeGreaterThan(360);
      expect(count).toBeLessThan(600);
    }
    expect(generateWorkerPin(1)).toMatch(/^[0-9]$/);
  });
});

describe("the PIN_LENGTH refusal sentence (independent)", () => {
  const detail = "A worker PIN must be at least 12 digits on this deployment";

  it.each([
    ["a minimum over twelve", { min: 13, max: 13 }],
    ["a zero minimum", { min: 0, max: 12 }],
    ["a reversed range", { min: 12, max: 6 }],
    ["a missing maximum", { min: 12 }],
  ])("falls back rather than naming a length no server takes: %s", (_label, params) => {
    const error = new ApiError(400, detail, [], null, null, "PIN_LENGTH", params);
    expect(mapServerError(en, error.detail, error.status, error.code, error)).toBe(detail);
  });

  it("names a 6–12 range in Telugu", () => {
    const error = new ApiError(400, detail, [], null, null, "PIN_LENGTH", { min: 6, max: 12 });
    expect(mapServerError(te, error.detail, error.status, error.code, error)).toBe(
      "పిన్ కోసం 6–12 అంకెలు వాడండి",
    );
  });

  it("leaves the same detail without the reason to its earlier handling", () => {
    // An older server sends only the detail: the page shows what it always did.
    expect(mapServerError(en, detail, 400, null, new ApiError(400, detail))).toBe(detail);
  });
});

describe("isFeatureDisabledError (independent)", () => {
  it("is true only for an ApiError, never for a look-alike object", () => {
    expect(isFeatureDisabledError({ status: 404, code: "FEATURE_DISABLED" })).toBe(false);
    expect(isFeatureDisabledError(new ApiError(404, "Worker roster is disabled.", [], "feature_disabled"))).toBe(false);
    expect(isFeatureDisabledError(new ApiError(404, "Worker roster is disabled.", [], "FEATURE_DISABLED"))).toBe(true);
  });
});

describe("the cluster's catalog strings match the spec", () => {
  it.each([
    ["screening.notAvailable", "Photo screening is not set up on this server."],
    ["team.sms.notAvailable", "SMS alerts are not switched on for this server."],
    ["worker.roster.disabled", "Tablet sign-in is off on this server. Ask the manager."],
    [
      "worker.roster.empty",
      "No workers have a tablet PIN yet — a manager can set PINs on the Team page.",
    ],
  ] as const)("en %s", (key, text) => {
    expect(translate("en", key)).toBe(text);
  });

  it.each([
    ["screening.notAvailable", "ఈ సర్వర్‌లో ఫోటో స్క్రీనింగ్ ఏర్పాటు చేయలేదు."],
    ["team.sms.notAvailable", "ఈ సర్వర్‌లో SMS హెచ్చరికలు ఆన్ చేయలేదు."],
    ["worker.roster.disabled", "ఈ సర్వర్‌లో టాబ్లెట్ సైన్-ఇన్ ఆఫ్‌లో ఉంది. మేనేజర్‌ను అడగండి."],
  ] as const)("te %s", (key, text) => {
    expect(translate("te", key)).toBe(text);
  });

  it("fills the PIN lines in both languages", () => {
    expect(translate("en", "team.pin.validation", { min: 4, max: 12 })).toBe("Use 4–12 digits for the PIN");
    expect(translate("en", "team.pin.validationExact", { n: 12 })).toBe("The PIN must be exactly 12 digits");
    expect(translate("te", "team.pin.validation", { min: 4, max: 12 })).toBe("పిన్ కోసం 4–12 అంకెలు వాడండి");
    expect(translate("te", "team.pin.validationExact", { n: 12 })).toBe("పిన్ సరిగ్గా 12 అంకెలు ఉండాలి");
    expect(translate("en", "team.pin.generate", { n: 12 })).toBe("Generate a 12-digit PIN");
    // The help no longer promises a fixed length the server may not take.
    expect(translate("en", "team.pin.help")).not.toMatch(/\d/);
    expect(translate("te", "team.pin.help")).not.toMatch(/\d/);
  });

  it("keeps the empty-roster words apart from 'no farm on this tablet' in Telugu", () => {
    const empty = translate("te", "worker.roster.empty");
    expect(empty).not.toBe(translate("te", "worker.needFarm.title"));
    expect(empty.startsWith("ఇంకా ఏ కార్మికుడికీ టాబ్లెట్ పిన్ లేదు — మేనేజర్ ")).toBe(true);
    // The Team page is named with the menu's own word.
    expect(empty).toContain(translate("te", "nav.team"));
  });
});
