"use client";

import { ClipboardList } from "lucide-react";

import type { DrenchVaccineGapOut } from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import { useLanguage, type Language, type TFn } from "@/lib/i18n";
import { programmeLabel } from "@/lib/task-title";

/** health-08-worm-checks (register Q8, CAL-DEWORMING): the herd rounds worked
 *  as worm checks (backend health_rounds.WORM_CHECK_ROUND_KEYS): the checks of
 *  1 June, 1 August and 1 October (every pen), the pre-kidding check of
 *  1 February and the kid-pen count before the kids' 4-month vaccines. */
export const WORM_CHECK_ROUND_KEYS: ReadonlySet<string> = new Set([
  "deworming_round",
  "prekidding_worm_check",
  "kid_pen_worm_count",
]);

/** The worm checks issued only in June-October (backend cadence
 *  _CALENDAR_ROUNDS months inside FAMACHA_WET_SEASON_MONTHS;
 *  tests/test_health_08_worm_checks_repair.py holds the two equal). Such a
 *  check is also that fortnight's FAMACHA scoring of every goat from 1 month,
 *  the kids under 2 months and the goats in purchase-batch quarantine it does
 *  not list too (register Q8, CAL-FAMACHA): the guide and the round panel say
 *  so on these checks only, and send the crew to the quarantine pen only last,
 *  after all the other pens, with that pen's own boots and tools (the batch's
 *  arrival duty: handle quarantine animals LAST). */
export const WET_SEASON_WORM_CHECK_KEYS: ReadonlySet<string> = new Set([
  "deworming_round",
]);

/** The pen egg limits, eggs per gram (backend health_rounds.
 *  WORM_CHECK_PEN_EPG_LIMITS; tests/test_health_08_worm_checks.py holds the
 *  two equal). A pen at or over its limit is drenched. */
export const WORM_CHECK_PEN_EPG_LIMITS: Readonly<Record<string, number>> = {
  PREGNANCY_LATE: 200,
  DELIVERY: 200,
  RECOVERY: 200,
  MALE_KIDS: 400,
  FEMALE_KIDS: 400,
  FOUNDATION: 400,
  BREEDING: 400,
  PREGNANCY_EARLY: 500,
  RESTING: 500,
};

/** Pens whose healthy adult does are spared a pen drench (backend
 *  health_rounds.WORM_CHECK_REFUGIA_PENS). */
export const WORM_CHECK_REFUGIA_PENS: readonly string[] = [
  "FOUNDATION",
  "BREEDING",
  "PREGNANCY_EARLY",
  "RESTING",
];

/** The pens of one limit, by their labels in ``language``. */
function pensAt(limit: number, language: Language): string {
  return Object.entries(WORM_CHECK_PEN_EPG_LIMITS)
    .filter(([, value]) => value === limit)
    .map(([code]) => enumLabel("bucket", code, language))
    .join(", ");
}

/** How to work a worm check (register CAL-DEWORMING, CAL-FAMACHA, H08-GAP,
 *  LITTER-CHECKS, CAL-BAKRID): the pooled dung sample; from June to October
 *  the fortnight's scoring of every goat from 1 month, the goats the check
 *  does not list too; the pen limits and the healthy adult does a pen drench
 *  spares; the eyelid rules below the limit (goats 2 months and older); the
 *  kid under 2 months and the scouring kid, each on its own line before the
 *  drug pairs (goats 2 months and older), so no catch-all reaches them; the
 *  nose rule (possible PPR); the Bakrid lot's hold; and how the round is
 *  recorded and closes: round 3, the goats checked and not dewormed are
 *  excluded before their pen is recorded, because a pen's record writes a
 *  deworming for every goat its review lists; round 4, a goat dewormed at
 *  once on the check day is recorded on the goat itself, and a pen's goats
 *  are excluded only once its egg count is back from the lab (an exclusion
 *  is final and the check closes once nothing is left, while the count
 *  decides the pen's drench). Shown with a worm-check round only; the stored
 *  counts, the pen decision and the automatic Bakrid hold come with
 *  tst-scores. */
export function WormCheckGuide({ roundKey }: { roundKey: string | null | undefined }) {
  const { t, language } = useLanguage();
  if (!roundKey || !WORM_CHECK_ROUND_KEYS.has(roundKey)) return null;
  return (
    <details
      data-testid="worm-check-guide"
      className="rounded-lg border border-border bg-muted/40 p-3 text-sm"
    >
      <summary className="flex cursor-pointer items-center gap-2 font-medium">
        <ClipboardList className="h-4 w-4" aria-hidden="true" />
        {t("health.wormCheck.title")}
      </summary>
      <div className="mt-2 space-y-1.5">
        <p data-testid="worm-check-guide-sample">{t("health.wormCheck.sample")}</p>
        {WET_SEASON_WORM_CHECK_KEYS.has(roundKey) ? (
          <p data-testid="worm-check-guide-wet-season">{t("health.wormCheck.wetSeason")}</p>
        ) : null}
        <p data-testid="worm-check-guide-limits">
          {t("health.wormCheck.limits", {
            pens200: pensAt(200, language),
            pens400: pensAt(400, language),
            pens500: pensAt(500, language),
            sparedPens: WORM_CHECK_REFUGIA_PENS.map((code) => enumLabel("bucket", code, language)).join(", "),
          })}
        </p>
        <p data-testid="worm-check-guide-scores">{t("health.wormCheck.scores")}</p>
        <p data-testid="worm-check-guide-young-kid">{t("health.wormCheck.youngKid")}</p>
        <p data-testid="worm-check-guide-scours">{t("health.wormCheck.scours")}</p>
        <p data-testid="worm-check-guide-drugs">{t("health.wormCheck.drugs")}</p>
        <p data-testid="worm-check-guide-nose">{t("health.wormCheck.nose")}</p>
        <p data-testid="worm-check-guide-bakrid">{t("health.wormCheck.bakridLot")}</p>
        <p data-testid="worm-check-guide-close">{t("health.wormCheck.close")}</p>
      </div>
    </details>
  );
}

/** health-08-worm-checks (H08-GAP): one listed animal's mark, the record of
 *  the other half of a drench-vaccine pair less than a week from the
 *  reviewed record's date. */
export function drenchGapRowText(gap: DrenchVaccineGapOut, t: TFn, language: Language): string {
  const date = formatDate(gap.date, language);
  if (gap.kind === "VACCINE") {
    return t("health.review.drenchGapVaccine", {
      programme: programmeLabel(gap.name ?? "", language),
      date,
    });
  }
  return gap.name
    ? t("health.review.drenchGapDrench", { date, product: gap.name })
    : t("health.review.drenchGapDrenchNoProduct", { date });
}

/** The one-animal record's note: the goat's drench (the record is a
 *  vaccine), or its vaccine dose (the record is a drench). */
export function drenchGapAnimalText(gap: DrenchVaccineGapOut, t: TFn, language: Language): string {
  const date = formatDate(gap.date, language);
  if (gap.kind === "VACCINE") {
    return t("health.form.drenchGapAnimalVaccine", {
      programme: programmeLabel(gap.name ?? "", language),
      date,
    });
  }
  return gap.name
    ? t("health.form.drenchGapAnimalDrench", { date, product: gap.name })
    : t("health.form.drenchGapAnimalDrenchNoProduct", { date });
}
