"use client";

import { useEffect, useRef } from "react";

import { useAuth } from "@/lib/auth-context";
import { toast } from "@/lib/toast";

/** Closes every open error toast. sonner's getToasts() can still list an
 *  error that `toast.dismiss()` closed (see lib/toast.ts); closing that one
 *  again by its id does nothing. */
export function dismissErrorToasts(): void {
  for (const item of toast.getToasts()) {
    if ("type" in item && item.type === "error") toast.dismiss(item.id);
  }
}

/**
 * Closes the open error toasts when the session leaves a person or a farm:
 * sign out, End shift on the shared tablet, or a farm switch (ui-bug-02).
 *
 * Error toasts now stay until closed (lib/toast.ts). Without this fence a
 * failure raised for one worker or farm would still be on screen for the
 * next worker who signs in on the same tablet, or under the next farm,
 * describing work that is not theirs. Success and info toasts keep their
 * short lifetime and are left alone, so the confirmations that ride a
 * session change (the tablet-pinned notice before its sign-out, the
 * worker's name after a PIN sign-in) still show. Arriving at a session
 * (nobody to a person, no farm to a farm) closes nothing.
 */
export function ToastScopeFence() {
  const { user, farmId } = useAuth();
  const userId = user?.id ?? null;
  const previous = useRef<{ userId: number | null; farmId: number | null }>({ userId, farmId });

  useEffect(() => {
    const before = previous.current;
    previous.current = { userId, farmId };
    const leftPerson = before.userId !== null && before.userId !== userId;
    const leftFarm = before.farmId !== null && before.farmId !== farmId;
    if (leftPerson || leftFarm) dismissErrorToasts();
  }, [userId, farmId]);

  return null;
}
