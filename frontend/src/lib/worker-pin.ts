/**
 * Tablet PINs at the server's length (ui-bug-09).
 *
 * The server accepts a PIN of capabilities.pinMinLength to pinMaxLength
 * digits (12 to 12 in production). The Team page's Add-worker and PIN
 * dialogs check that range before sending, generate exactly the shortest
 * length the server takes, and state the range before and at a failure
 * (WCAG 2.2 SC 3.3.2 Labels or Instructions, SC 3.3.3 Error Suggestion).
 */

import type { Capabilities } from "@/lib/capabilities";
import type { TFn } from "@/lib/i18n";

/** The PIN lengths a server accepts, both inclusive. */
export type PinLengthRule = Readonly<{ min: number; max: number }>;

export function pinLengthRule(capabilities: Pick<Capabilities, "pinMinLength" | "pinMaxLength">): PinLengthRule {
  return { min: capabilities.pinMinLength, max: capabilities.pinMaxLength };
}

/** `^[0-9]{min,max}$`: digits only, within the server's range. */
export function workerPinPattern({ min, max }: PinLengthRule): RegExp {
  return new RegExp(`^[0-9]{${min},${max}}$`);
}

/** The sentence naming the accepted length: "The PIN must be exactly 12
 *  digits" when the range is one length, "Use 4–12 digits for the PIN"
 *  otherwise. The same words show under the field and in its error. */
export function pinLengthMessage(t: TFn, { min, max }: PinLengthRule): string {
  return min === max
    ? t("team.pin.validationExact", { n: min })
    : t("team.pin.validation", { min, max });
}

/** A uniformly random PIN of exactly `length` digits (the server's minimum:
 *  12 in production). Bytes of 250 and above are dropped rather than reduced
 *  modulo ten, which would favour the digits 0–5. */
export function generateWorkerPin(length: number): string {
  let pin = "";
  while (pin.length < length) {
    const random = crypto.getRandomValues(new Uint8Array(16));
    for (const byte of random) {
      if (byte < 250 && pin.length < length) pin += String(byte % 10);
    }
  }
  return pin;
}
