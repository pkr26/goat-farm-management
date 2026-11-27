"use client";

import { TriangleAlert, WifiOff, type LucideIcon } from "lucide-react";
import { useSyncExternalStore, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { useT } from "@/lib/i18n";
import { cn } from "@/lib/utils";

function subscribeConnectivity(onChange: () => void): () => void {
  window.addEventListener("online", onChange);
  window.addEventListener("offline", onChange);
  return () => {
    window.removeEventListener("online", onChange);
    window.removeEventListener("offline", onChange);
  };
}

/** The browser's own connectivity verdict; the server render assumes online. */
function useBrowserOnline(): boolean {
  return useSyncExternalStore(
    subscribeConnectivity,
    () => navigator.onLine,
    () => true,
  );
}

/**
 * A load failure (UI-069). EmptyState is for a list that loaded and is
 * empty; a failure must never look like one. This is the other state:
 * destructive tint with a solid border, a warning icon (no-signal when the
 * browser is offline), its own title, and a built-in touch-size Retry.
 * role=alert announces it (WCAG 2.2 SC 4.1.3), and the icon and title differ
 * from every empty state, so the tint is never the only cue (SC 1.4.1).
 *
 * `variant="inline"` is the compact row for a failure inside a card or a
 * header; the default panel replaces a page's or a card's whole content.
 * Pages keep their PageHeader and section tabs around it.
 */
export function ErrorState({
  title,
  description,
  onRetry,
  retryLabel,
  retryDisabled = false,
  retrySize = "default",
  icon,
  variant = "panel",
  children,
  className,
}: {
  title: ReactNode;
  description?: ReactNode;
  /** Renders the Retry button; omit it for a failure retrying cannot fix. */
  onRetry?: () => void;
  /** Defaults to common.retry. */
  retryLabel?: ReactNode;
  retryDisabled?: boolean;
  /** "large" is the worker tablet's oversized Retry. */
  retrySize?: "default" | "large";
  /** Overrides the warning / no-signal icon. */
  icon?: LucideIcon;
  variant?: "panel" | "inline";
  /** Extra actions after Retry (a back link, "Clear filters"). */
  children?: ReactNode;
  className?: string;
}) {
  const t = useT();
  const online = useBrowserOnline();
  const Icon = icon ?? (online ? TriangleAlert : WifiOff);
  const hasDescription = Boolean(description) || description === 0;
  const hasActions = onRetry !== undefined || Boolean(children) || children === 0;
  const inline = variant === "inline";

  return (
    <div
      role="alert"
      data-tone="error"
      data-variant={variant}
      className={cn(
        "rounded-xl border border-destructive bg-destructive/5 dark:border-destructive/80 dark:bg-destructive/10",
        inline
          ? "flex flex-wrap items-center gap-3 px-3 py-2.5 text-left"
          : "flex flex-col items-center justify-center gap-2 px-6 py-10 text-center",
        className,
      )}
    >
      <span
        className={cn(
          "flex shrink-0 items-center justify-center bg-destructive/10 text-destructive ring-1 ring-destructive/30 dark:bg-destructive/20",
          inline ? "size-8 rounded-lg [&_svg]:size-4" : "size-12 rounded-2xl [&_svg]:size-6",
        )}
      >
        <Icon aria-hidden="true" />
      </span>
      <div className={cn("min-w-0", inline ? "flex-1 space-y-0.5" : "space-y-1")}>
        {/* A visual paragraph, as in EmptyState: it often sits directly under
         * the page's h1, and a heading here would skip a level. */}
        <p className={cn("font-heading font-semibold text-destructive", inline ? "text-sm" : "text-base")}>
          {title}
        </p>
        {hasDescription && (
          <p className={cn("text-sm text-muted-foreground", !inline && "mx-auto max-w-md")}>
            {description}
          </p>
        )}
      </div>
      {hasActions && (
        <div className={cn("flex flex-wrap items-center gap-2", inline ? "" : "mt-2 justify-center")}>
          {onRetry !== undefined && (
            <Button
              type="button"
              variant="outline"
              size="lg"
              disabled={retryDisabled}
              onClick={onRetry}
              className={retrySize === "large" ? "h-14 min-w-40 px-8 text-lg" : "h-11 px-5"}
            >
              {retryLabel ?? t("common.retry")}
            </Button>
          )}
          {children}
        </div>
      )}
    </div>
  );
}
