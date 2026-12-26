"use client";

import { AlertTriangle } from "lucide-react";

import { StatusBadge } from "@/components/status-badge";
import { useT } from "@/lib/i18n";

/**
 * duties-07 (UI-053, product-ux-gaps-3): a duty the verifier sent back comes
 * back to the worker's tablet PENDING, with the reason the verifier typed
 * ('Trough still dirty – scrub and refill'). Without it the duty looked like
 * a fresh one and was done again without the fix. The duty card and the
 * offline page both show the badge and this callout.
 *
 * The note is the verifier's own words, in whatever language they typed it:
 * it is shown as written, inside the localized 'Sent back: …' sentence.
 */
export function SentBackNote({ note, testId }: { note: string; testId: string }) {
  const t = useT();
  return (
    <div
      data-testid={testId}
      className="flex items-start gap-2 rounded-lg border border-warning/50 bg-warning-tint p-3 text-sm text-warning-tint-foreground"
    >
      <AlertTriangle aria-hidden className="mt-0.5 size-4 shrink-0" />
      <p className="min-w-0 break-words">{t("worker.card.sentBackNote", { note })}</p>
    </div>
  );
}

/** The 'Sent back' badge under the duty's title, at the tablet's text size. */
export function SentBackBadge({ testId }: { testId: string }) {
  const t = useT();
  return (
    <StatusBadge status="REJECTED" className="h-auto min-h-6 text-sm" data-testid={testId}>
      {t("worker.card.sentBack")}
    </StatusBadge>
  );
}
