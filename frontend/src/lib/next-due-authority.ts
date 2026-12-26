/**
 * The next-due authorities the server writes itself (dated-repeats-and-
 * young-stock-guards; kidding-litter-and-colostrum), shown in the reader's
 * language wherever a record's next-due date is listed. Any other authority
 * is what a person typed (the vet's note, a camp slip) and is shown as typed.
 *
 * The keys are the server's strings exactly (backend services/health.py
 * ET_FINISHER_NEXT_DUE_AUTHORITY, ET_GROWER_NEXT_DUE_AUTHORITY and
 * KID_EARLY_ET_NEXT_DUE_AUTHORITY); the English label equals each one.
 */

import type { TFn } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";

export const SERVER_NEXT_DUE_AUTHORITIES: Readonly<Record<string, MessageKey>> = {
  "Farm protocol: finisher ET": "health.log.nextDueAuthority.finisherEt",
  "Farm protocol: grower ET": "health.log.nextDueAuthority.growerEt",
  "Farm protocol: dam not protected": "health.log.nextDueAuthority.kidEarlyEt",
};

/** The authority to show beside a next-due date. A typed authority that
 *  happens to be an object prototype's name ('toString', 'constructor') is
 *  shown as typed: only the table's own keys are the server's. */
export function nextDueAuthorityLabel(authority: string, t: TFn): string {
  const trimmed = authority.trim();
  return Object.hasOwn(SERVER_NEXT_DUE_AUTHORITIES, trimmed)
    ? t(SERVER_NEXT_DUE_AUTHORITIES[trimmed] as MessageKey)
    : authority;
}
