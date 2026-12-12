/**
 * ui-bug-09: reading the server's capabilities, the tablet PIN rules at its
 * length, and the PIN_LENGTH refusal.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import type { PermissionsOut } from "@/api/generated/models";
import { ApiError } from "@/lib/api-client";
import {
  capabilitiesFrom,
  FEATURE_DISABLED,
  isFeatureDisabledError,
  UNKNOWN_CAPABILITIES,
  WORKER_PIN_MAX_LENGTH,
} from "@/lib/capabilities";
import { translate, type TFn } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";
import { generateWorkerPin, pinLengthMessage, workerPinPattern } from "@/lib/worker-pin";

const en: TFn = (key, vars) => translate("en", key, vars);
const te: TFn = (key, vars) => translate("te", key, vars);

const CAPABILITIES = {
  screening: true,
  sms: false,
  worker_roster: true,
  worker_pin_min_length: 6,
  worker_pin_max_length: 12,
};

function payload(capabilities: unknown): PermissionsOut {
  return { is_owner: true, permissions: [], capabilities } as unknown as PermissionsOut;
}

describe("capabilitiesFrom", () => {
  it("reads the server's answer", () => {
    expect(capabilitiesFrom(payload(CAPABILITIES))).toEqual({
      known: true,
      screening: true,
      sms: false,
      workerRoster: true,
      pinMinLength: 6,
      pinMaxLength: 12,
    });
  });

  it("offers nothing and asks a 12-digit PIN until the server has answered", () => {
    expect(capabilitiesFrom(undefined)).toBe(UNKNOWN_CAPABILITIES);
    expect(UNKNOWN_CAPABILITIES).toEqual({
      known: false,
      screening: false,
      sms: false,
      workerRoster: false,
      pinMinLength: 12,
      pinMaxLength: 12,
    });
  });

  it.each([
    ["no capabilities (an older server)", undefined],
    ["null", null],
    ["a flag that is not a boolean", { ...CAPABILITIES, screening: "true" }],
    ["a missing flag", { ...CAPABILITIES, sms: undefined }],
    ["a minimum under 4", { ...CAPABILITIES, worker_pin_min_length: 3 }],
    ["a maximum over 12", { ...CAPABILITIES, worker_pin_max_length: 13 }],
    ["a fractional length", { ...CAPABILITIES, worker_pin_min_length: 6.5 }],
    ["a minimum above the maximum", { ...CAPABILITIES, worker_pin_min_length: 12, worker_pin_max_length: 6 }],
  ])("fails closed on %s", (_label, capabilities) => {
    expect(capabilitiesFrom(payload(capabilities))).toBe(UNKNOWN_CAPABILITIES);
  });
});

describe("isFeatureDisabledError", () => {
  it("recognises only the switched-off feature's 404", () => {
    expect(isFeatureDisabledError(new ApiError(404, "Worker roster is disabled.", [], "FEATURE_DISABLED"))).toBe(true);
    expect(isFeatureDisabledError(new ApiError(404, "Not Found"))).toBe(false);
    expect(isFeatureDisabledError(new ApiError(503, "Unavailable", [], "FEATURE_DISABLED"))).toBe(false);
    expect(isFeatureDisabledError(new TypeError("Failed to fetch"))).toBe(false);
    expect(isFeatureDisabledError(null)).toBe(false);
  });
});

describe("tablet PINs at the server's length", () => {
  it("matches ^[0-9]{min,max}$", () => {
    const production = workerPinPattern({ min: 12, max: 12 });
    expect(production.test("123456789012")).toBe(true);
    expect(production.test("123456")).toBe(false);
    expect(production.test("1234567890123")).toBe(false);
    expect(production.test("12345678901a")).toBe(false);
    const development = workerPinPattern({ min: 4, max: 12 });
    expect(development.test("1234")).toBe(true);
    expect(development.test("123")).toBe(false);
    expect(development.test("123456789012")).toBe(true);
    expect(development.test(" 1234")).toBe(false);
  });

  it("states one length exactly and a range as a range, in both languages", () => {
    expect(pinLengthMessage(en, { min: 12, max: 12 })).toBe("The PIN must be exactly 12 digits");
    expect(pinLengthMessage(en, { min: 4, max: 12 })).toBe("Use 4–12 digits for the PIN");
    expect(pinLengthMessage(te, { min: 12, max: 12 })).toBe("పిన్ సరిగ్గా 12 అంకెలు ఉండాలి");
    expect(pinLengthMessage(te, { min: 6, max: 12 })).toBe("పిన్ కోసం 6–12 అంకెలు వాడండి");
  });

  it.each([4, 6, 12])("generates exactly %i digits", (length) => {
    for (let draw = 0; draw < 20; draw += 1) {
      expect(generateWorkerPin(length)).toMatch(new RegExp(`^\\d{${length}}$`));
    }
  });
});

describe("the PIN_LENGTH refusal (ui-bug-09)", () => {
  const detail = "A worker PIN must be at least 12 digits on this deployment";

  it.each([
    ["en", { min: 12, max: 12 }, "The PIN must be exactly 12 digits"],
    ["en", { min: 6, max: 12 }, "Use 6–12 digits for the PIN"],
    ["te", { min: 12, max: 12 }, "పిన్ సరిగ్గా 12 అంకెలు ఉండాలి"],
  ] as const)("names the server's length (%s %o)", (language, params, sentence) => {
    const error = new ApiError(400, detail, [], null, null, "PIN_LENGTH", params);
    expect(mapServerError(language === "en" ? en : te, error.detail, error.status, error.code, error)).toBe(
      sentence,
    );
  });

  it("falls back to the detail when the parameters cannot fill the sentence", () => {
    const error = new ApiError(400, detail, [], null, null, "PIN_LENGTH", { min: "twelve" });
    expect(mapServerError(en, error.detail, error.status, error.code, error)).toBe(detail);
  });
});

describe("the frontend's copies of the backend's PIN and feature constants", () => {
  const backend = (file: string) =>
    readFileSync(join(process.cwd(), "..", "backend", "app", ...file.split("/")), "utf8");

  it("WORKER_PIN_MAX_LENGTH matches backend schemas/auth.py", () => {
    const match = backend("schemas/auth.py").match(/^WORKER_PIN_MAX_LENGTH = (\d+)$/m);
    expect(match?.[1]).toBe(String(WORKER_PIN_MAX_LENGTH));
  });

  it("FEATURE_DISABLED matches backend schemas/common.py", () => {
    const match = backend("schemas/common.py").match(/^FEATURE_DISABLED = "([A-Z_]+)"$/m);
    expect(match?.[1]).toBe(FEATURE_DISABLED);
  });
});
