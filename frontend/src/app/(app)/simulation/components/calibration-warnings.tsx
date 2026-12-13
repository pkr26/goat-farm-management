"use client";

/**
 * The warnings a farm calibration carries (FarmCalibrationOut.warnings): the
 * evidence areas that kept their preset values, the inputs calibrated from too
 * few records, history the calibration had to cut. They are meant for lending
 * and investment decisions, so every page that applies a calibration shows
 * them: the Simulation editor's calibration card, and the Planner's basis
 * after "Use farm records" (ui-bug-11). Telugu goes through the same
 * calibrationWarningText the calculation methods use.
 */

import { ShieldAlert } from "lucide-react";

import { useLanguage, useT } from "@/lib/i18n";
import { calibrationWarningText } from "@/lib/simulation-evidence-text";

export function CalibrationWarnings({
  warnings,
  title,
  testId,
}: {
  warnings: readonly string[];
  /** A heading above the list (the Planner's "Check before lending decisions"). */
  title?: string;
  testId?: string;
}) {
  const t = useT();
  const { language } = useLanguage();
  if (warnings.length === 0) return null;
  return (
    <div
      role="status"
      data-testid={testId}
      className="flex gap-2 rounded-lg border border-warning/40 bg-warning-tint/60 px-3 py-2 text-sm text-warning-tint-foreground"
    >
      <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
      <div className="space-y-1">
        {title && <p className="font-medium">{title}</p>}
        {warnings.map((warning) => (
          <p key={warning}>{calibrationWarningText(warning, t, language)}</p>
        ))}
      </div>
    </div>
  );
}
