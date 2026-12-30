"use client";

/**
 * A form that writes straight to the server (no tablet outbox) says so while
 * the device has no signal: the save would fail, and what was typed stays on
 * the page until the signal is back (quarantine-v2 round B, repair 5, IR38).
 */

import { WifiOff } from "lucide-react";

import { useOnline } from "@/lib/use-online";
import { useT } from "@/lib/i18n";

export function NeedsConnection() {
  const t = useT();
  if (useOnline()) return null;
  return (
    <p
      role="status"
      data-testid="needs-connection"
      className="flex items-start gap-2 rounded-md border border-warning/50 bg-warning-tint p-2 text-sm text-warning-tint-foreground dark:border-warning/40"
    >
      <WifiOff className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      {t("common.needsConnection")}
    </p>
  );
}
