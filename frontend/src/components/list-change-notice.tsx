"use client";

/**
 * Repair 5 (F8, S7): the goats of a quarantine form changed while it was open
 * (one died or left, one arrived). What was typed stays; this says who.
 */

import { useT } from "@/lib/i18n";

export interface ListChange {
  /** Ear tags. */
  left: string[];
  joined: string[];
}

export function ListChangeNotice({ change }: { change: ListChange }) {
  const t = useT();
  return (
    <div
      role="status"
      data-testid="list-change"
      className="space-y-1 rounded-md border border-warning/50 bg-warning-tint p-3 text-sm text-warning-tint-foreground dark:border-warning/40"
    >
      {change.left.length > 0 ? (
        <p data-testid="list-change-left">{t("quarantine.list.left", { tags: change.left.join(", ") })}</p>
      ) : null}
      {change.joined.length > 0 ? (
        <p data-testid="list-change-joined">
          {t("quarantine.list.joined", { tags: change.joined.join(", ") })}
        </p>
      ) : null}
      <p>{t("quarantine.list.typedKept")}</p>
    </div>
  );
}
