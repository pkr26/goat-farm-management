/**
 * The server's switched-off features and tablet PIN length (ui-bug-09).
 *
 * GET /api/auth/permissions carries `capabilities`, the same for every farm
 * and caller: Photo screening, SMS alerts and the shared tablet's roster may
 * be off on a server, and its tablet PINs take worker_pin_min_length to
 * worker_pin_max_length digits (12 to 12 in production). The app hides what
 * is off instead of offering it and failing with "try again", and checks a
 * PIN at the server's length before sending it.
 *
 * Until the server has answered, and for an answer without a well-formed
 * `capabilities` object, everything reads as off and the PIN length as
 * exactly 12: a feature is offered only once the server says it is on, and
 * a 12-digit PIN is one every deployment accepts.
 */

import type { PermissionsOut } from "@/api/generated/models";
import { ApiError } from "@/lib/api-client";

export type Capabilities = {
  /** The server said so. False while unknown, when every flag below is off. */
  known: boolean;
  /** Photo screening (GOATFARM_SCREENING_ENABLED). */
  screening: boolean;
  /** SMS alerts: notifications are on and their provider can send. Every
   *  SMS form takes this gate (the Team page's worker settings today; a
   *  worker's own "My SMS alerts" form, platform-05, must too). */
  sms: boolean;
  /** The shared tablet's tap-your-name sign-in (GOATFARM_WORKER_ROSTER_ENABLED). */
  workerRoster: boolean;
  /** The tablet PIN lengths this server accepts, both inclusive. */
  pinMinLength: number;
  pinMaxLength: number;
};

/** The longest tablet PIN any deployment accepts (backend
 *  schemas.auth.WORKER_PIN_MAX_LENGTH). */
export const WORKER_PIN_MAX_LENGTH = 12;
/** The shortest PIN floor a deployment may configure
 *  (GOATFARM_WORKER_PIN_MIN_LENGTH, at least 4). */
const WORKER_PIN_MIN_FLOOR = 4;

export const UNKNOWN_CAPABILITIES: Readonly<Capabilities> = Object.freeze({
  known: false,
  screening: false,
  sms: false,
  workerRoster: false,
  pinMinLength: WORKER_PIN_MAX_LENGTH,
  pinMaxLength: WORKER_PIN_MAX_LENGTH,
});

function pinLength(value: unknown): number | null {
  return typeof value === "number" &&
    Number.isInteger(value) &&
    value >= WORKER_PIN_MIN_FLOOR &&
    value <= WORKER_PIN_MAX_LENGTH
    ? value
    : null;
}

/** The capabilities in a permissions answer, or UNKNOWN_CAPABILITIES when
 *  there is no answer or it carries none (an older server) or a malformed
 *  one. */
export function capabilitiesFrom(payload: PermissionsOut | undefined): Readonly<Capabilities> {
  const raw: unknown = payload?.capabilities;
  if (raw === null || typeof raw !== "object") return UNKNOWN_CAPABILITIES;
  const fields = raw as Record<string, unknown>;
  const min = pinLength(fields.worker_pin_min_length);
  const max = pinLength(fields.worker_pin_max_length);
  if (
    typeof fields.screening !== "boolean" ||
    typeof fields.sms !== "boolean" ||
    typeof fields.worker_roster !== "boolean" ||
    min === null ||
    max === null ||
    min > max
  ) {
    return UNKNOWN_CAPABILITIES;
  }
  return {
    known: true,
    screening: fields.screening,
    sms: fields.sms,
    workerRoster: fields.worker_roster,
    pinMinLength: min,
    pinMaxLength: max,
  };
}

/** The ErrorOut code of a 404 from a route whose feature the server has
 *  switched off (backend schemas.common.FEATURE_DISABLED): today the worker
 *  roster behind the tablet's tap-your-name screen. */
export const FEATURE_DISABLED = "FEATURE_DISABLED";

/** Whether a failed request met a feature this server has switched off. */
export function isFeatureDisabledError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404 && error.code === FEATURE_DISABLED;
}
