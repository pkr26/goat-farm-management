/**
 * Who may void a health record, and how the void's lines are worded (hfu-09).
 *
 * canVoidHealthEvent mirrors the API's rule (backend api/health.py
 * _void_core): health.manage, and then the farm owner on any live record,
 * any day, or the record's creator on the farm day it was entered, for a
 * record without a current medicine withdrawal or a scheduled-disease
 * suspicion. The server decides; this only hides an action it would refuse.
 */

import type { HealthEventOut, HealthEventUnaskedOutReason } from "@/api/generated/models";
import { useAuth } from "@/lib/auth-context";
import { farmDateOfInstant, farmToday } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n";

export interface HealthVoidViewer {
  canManage: boolean;
  isOwner: boolean;
  userId: number | null | undefined;
  /** The farm's business date (farmToday()). */
  today: string;
}

/** The signed-in viewer of a health list, as canVoidHealthEvent reads it. */
export function useHealthVoidViewer(canManage: boolean, isOwner: boolean): HealthVoidViewer {
  const { user } = useAuth();
  return { canManage, isOwner, userId: user?.id, today: farmToday() };
}

/** The record holds a medicine withdrawal through today or later. */
export function holdsCurrentWithdrawal(event: HealthEventOut, today: string): boolean {
  return event.withdrawal_until != null && event.withdrawal_until >= today;
}

export function canVoidHealthEvent(event: HealthEventOut, viewer: HealthVoidViewer): boolean {
  if (!viewer.canManage || event.voided_at != null) return false;
  if (viewer.isOwner) return true;
  return (
    viewer.userId != null &&
    event.created_by_id === viewer.userId &&
    farmDateOfInstant(event.created_at) === viewer.today &&
    !holdsCurrentWithdrawal(event, viewer.today) &&
    !event.suspected_scheduled_disease
  );
}

/** The sentence for a dose no duty asks for now, by its reason (I25): a
 * quarantine arrival's vaccine her protocol never gives, and a kid too young
 * for it, are never told to be dosed now. */
export function unaskedMessageKey(reason: HealthEventUnaskedOutReason): MessageKey {
  if (reason === "QUARANTINE") return "health.void.unaskedQuarantine";
  if (reason === "AGE") return "health.void.unaskedAge";
  return "health.void.unasked";
}
