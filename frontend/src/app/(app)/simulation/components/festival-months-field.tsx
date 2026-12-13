"use client";

/** The Bakrid festival months of the assumptions editor (planning-01).
 *
 * The list counts simulation months from the start month. Where it came from
 * decides what the editor may do with it (lib/festival-months.ts):
 * - the embedded Bakrid calendar ("auto"): shown read-only, as the calendar
 *   months the run prices. The server works it out again for the start month
 *   and horizon on every run and save, so a start-month or horizon change
 *   never leaves it on the wrong months, and it is never checked against the
 *   horizon here. The months shown come from the same calendar for the
 *   current start month and horizon (lib/bakrid-calendar.ts), not from the
 *   list the document holds, which was worked out for its anchor and can stop
 *   short of a longer window. "Customize" copies exactly those months as the
 *   user's own list (it needs a real start month to count them from);
 * - the user's own list ("custom"): typed, checked for whole numbers from 1
 *   and duplicates only (months past the horizon are left out of the run, as
 *   the server does), and "Reset to Bakrid calendar" hands it back to the
 *   calendar;
 * - confirmed festival dates ("dates"): the server works the months out from
 *   the dates, so the list is not shown for editing.
 */

import { useEffect, useRef, type ReactNode } from "react";

import type { SalesAssumptions } from "@/api/generated/models";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import {
  bakridYearMonths,
  festivalSource,
  isYearMonth,
  yearMonthAt,
} from "@/lib/festival-months";
import { formatYearMonth } from "@/lib/format";
import { useLanguage, useT } from "@/lib/i18n";

import { NumberArrayInput, type NumberArrayRule } from "./number-inputs";

export function FestivalMonthsField({
  id,
  label,
  heading,
  helpButton,
  sales,
  start,
  horizon,
  rule,
  onCommit,
  onCustomize,
  onReset,
  onValidityChange,
}: {
  id: string;
  /** The typed list's label ("… (simulation months, comma-separated)"). */
  label: string;
  /** The field's plain name, over the read-only calendar or dates note. */
  heading: string;
  helpButton: ReactNode;
  sales: SalesAssumptions;
  start: string | undefined;
  horizon: number;
  rule: NumberArrayRule;
  onCommit: (months: number[]) => void;
  onCustomize: () => void;
  onReset: () => void;
  onValidityChange: (valid: boolean) => void;
}) {
  const t = useT();
  const { language } = useLanguage();
  const source = festivalSource(sales);
  const months = sales.festival_sale_months ?? [];

  // Only the user's own list has an input. When it gives way to the
  // calendar or to confirmed dates, a draft it was still holding must not
  // keep Run and Save disabled.
  const notifyValidity = useRef(onValidityChange);
  useEffect(() => {
    notifyValidity.current = onValidityChange;
  });
  useEffect(() => {
    if (source !== "custom") notifyValidity.current(true);
  }, [source]);

  const calendar = (yearMonths: string[]) =>
    yearMonths.map((yearMonth) => formatYearMonth(yearMonth, language)).join(", ");

  if (source === "dates")
    return (
      <div className="space-y-1.5 sm:col-span-2 lg:col-span-3" data-festival-source={source}>
        <div className="flex items-center gap-1.5">
          <span className="text-sm font-medium">{heading}</span>
          {helpButton}
        </div>
        <p data-testid="festival-months-dates" className="text-xs text-muted-foreground">
          {t("simulation.festivalMonths.fromDates")}
        </p>
      </div>
    );

  if (source === "auto") {
    const bakridMonths = bakridYearMonths(start, horizon);
    return (
      <div className="space-y-1.5 sm:col-span-2 lg:col-span-3" data-festival-source={source}>
        <div className="flex items-center gap-1.5">
          <span className="text-sm font-medium">{heading}</span>
          {helpButton}
        </div>
        <div
          data-testid="festival-months-auto"
          className="flex flex-wrap items-center gap-2 rounded-lg border px-3 py-2"
        >
          <span className="rounded-md bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300">
            {t("simulation.festivalMonths.auto")}
          </span>
          {bakridMonths.length > 0 && (
            <span className="text-sm">
              {t("simulation.festivalMonths.autoMonths", { months: calendar(bakridMonths) })}
            </span>
          )}
          {bakridMonths.length > 0 && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="ms-auto"
              data-testid="festival-months-customize"
              onClick={onCustomize}
            >
              {t("simulation.festivalMonths.customize")}
            </Button>
          )}
        </div>
        <p className="text-xs text-muted-foreground">{t("simulation.festivalMonths.autoHelp")}</p>
      </div>
    );
  }

  const known = isYearMonth(start);
  const inRun = months.filter((month) => month <= horizon);
  const pastHorizon = months.filter((month) => month > horizon);
  return (
    <div className="space-y-1.5 sm:col-span-2 lg:col-span-3" data-festival-source={source}>
      <div className="flex items-center gap-1.5">
        <Label htmlFor={id}>{label}</Label>
        {helpButton}
      </div>
      <NumberArrayInput
        id={id}
        value={months}
        rule={rule}
        onValidityChange={onValidityChange}
        onCommit={onCommit}
      />
      {known && inRun.length > 0 && (
        <p data-testid="festival-months-calendar" className="text-xs text-muted-foreground">
          {t("simulation.festivalMonths.calendar", {
            months: calendar(inRun.map((month) => yearMonthAt(start, month))),
          })}
        </p>
      )}
      {pastHorizon.length > 0 && (
        <p data-testid="festival-months-past-horizon" className="text-xs text-muted-foreground">
          {t("simulation.festivalMonths.pastHorizon", { months: pastHorizon.join(", ") })}
        </p>
      )}
      <Button
        type="button"
        variant="outline"
        size="sm"
        data-testid="festival-months-reset"
        onClick={onReset}
      >
        {t("simulation.festivalMonths.reset")}
      </Button>
    </div>
  );
}
