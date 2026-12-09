"use client"

import { useTheme } from "next-themes"
import { Toaster as Sonner, type ToasterProps } from "sonner"
import { CircleCheckIcon, InfoIcon, TriangleAlertIcon, OctagonXIcon, Loader2Icon } from "lucide-react"

import { useT } from "@/lib/i18n"

/**
 * sonner's per-type colour variables, mapped to the app's semantic tokens
 * (UI-068). sonner injects its stylesheet unlayered at runtime, so Tailwind
 * classes passed through `toastOptions.classNames` (which live in
 * `@layer utilities`) always lost to it and every toast took the neutral
 * --normal-bg. These are the variables sonner's own rich-colour rules read,
 * so they apply whatever the cascade layers. They are set inline on the
 * toaster, which also beats sonner's per-theme defaults; the tokens resolve
 * per theme by themselves. Font size and the close button's size live in
 * globals.css.
 */
const TOAST_TONE_VARIABLES = {
  "--normal-bg": "var(--popover)",
  "--normal-text": "var(--popover-foreground)",
  "--normal-border": "var(--border)",
  "--normal-bg-hover": "var(--muted)",
  "--normal-border-hover": "var(--border)",
  "--border-radius": "var(--radius)",
  "--success-bg": "var(--success-tint)",
  "--success-border": "color-mix(in oklab, var(--success) 40%, transparent)",
  "--success-text": "var(--success-tint-foreground)",
  "--info-bg": "var(--info-tint)",
  "--info-border": "color-mix(in oklab, var(--info) 40%, transparent)",
  "--info-text": "var(--info-tint-foreground)",
  "--warning-bg": "var(--warning-tint)",
  "--warning-border": "color-mix(in oklab, var(--warning) 40%, transparent)",
  "--warning-text": "var(--warning-tint-foreground)",
  // Opaque (the toast floats over the page), with a solid destructive
  // border so a failure reads as one at a glance. Text on this fill is at
  // least 4.9:1 in both themes.
  "--error-bg": "color-mix(in oklab, var(--destructive) 10%, var(--popover))",
  "--error-border": "var(--destructive)",
  "--error-text": "var(--destructive)",
} as React.CSSProperties

const Toaster = ({ ...props }: ToasterProps) => {
  const { theme = "system" } = useTheme()
  const t = useT()

  return (
    <Sonner
      theme={theme as ToasterProps["theme"]}
      className="toaster group"
      richColors
      // Each glyph carries the toast's tone as a semantic hook (sonner owns
      // the <li> and passes no attributes through). The icon and its shape
      // differ per tone, so colour is never the only cue (SC 1.4.1).
      icons={{
        success: (
          <CircleCheckIcon className="size-4" data-tone="success" />
        ),
        info: (
          <InfoIcon className="size-4" data-tone="info" />
        ),
        warning: (
          <TriangleAlertIcon className="size-4" data-tone="warning" />
        ),
        error: (
          <OctagonXIcon className="size-4" data-tone="error" />
        ),
        loading: (
          <Loader2Icon className="size-4 animate-spin" />
        ),
      }}
      style={TOAST_TONE_VARIABLES}
      // The region's landmark name (sonner appends its hotkey, "alt+T"):
      // read in the active language like the close button below.
      containerAriaLabel={t("common.notifications")}
      toastOptions={{
        // Error toasts carry a close button (lib/toast.ts); its name is read
        // aloud, so it follows the active language.
        closeButtonAriaLabel: t("common.close"),
      }}
      {...props}
    />
  )
}

export { Toaster }
