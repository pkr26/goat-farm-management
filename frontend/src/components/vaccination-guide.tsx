"use client";

import { Syringe } from "lucide-react";
import type { ReactNode } from "react";

import { useLanguage } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";
import { REASON_BULLETS } from "@/lib/vaccine-deferrals";

/** The bullets' test hooks, by their catalog key's last part. */
function bulletSlug(key: MessageKey): string {
  return key.split(".").pop() ?? key;
}

/** The steps after step 1, in the order of work (herd-vaccines-01-cadence,
 *  pa-23 part 1): pen and look (2), live and killed (3), 'Not fit today' (4),
 *  vaccinate (5), leave out the goats not vaccinated (6), record while the
 *  goats are watched for an hour (7), owed lists and camps (8). */
const LATER_STEPS: readonly MessageKey[] = [
  "health.vaxGuide.step2",
  "health.vaxGuide.step3",
  "health.vaxGuide.step4",
  "health.vaxGuide.step5",
  "health.vaxGuide.step6",
  "health.vaxGuide.step7",
  "health.vaxGuide.step8",
];

/** Step 4's same-day actions. */
const STEP4_BULLETS: readonly MessageKey[] = [
  "health.vaxGuide.step4Drench",
  "health.vaxGuide.step4Fever",
  "health.vaxGuide.step4Other",
];

/** Step 5's handling rules (herd-vaccines-01-cadence, pa-23 part 1): cold
 *  chain, live vials, needles and syringes, the injection site, the dose,
 *  sharps, and a needle prick. Each rule is written here once. */
const STEP5_BULLETS: readonly MessageKey[] = [
  "health.vaxGuide.step5Cold",
  "health.vaxGuide.step5Live",
  "health.vaxGuide.step5Needle",
  "health.vaxGuide.step5Site",
  "health.vaxGuide.step5Dose",
  "health.vaxGuide.step5Sharps",
  "health.vaxGuide.step5NeedleStick",
];

/** The bullets a step carries, if any. */
const STEP_BULLETS: Readonly<Partial<Record<MessageKey, readonly MessageKey[]>>> = {
  "health.vaxGuide.step4": STEP4_BULLETS,
  "health.vaxGuide.step5": STEP5_BULLETS,
};

/** herd-round-deferrals-and-spacing (R16): the crew's one procedure, 'Before
 *  you vaccinate' (P1), on every vaccine surface: a herd round, a batch duty,
 *  a goat's own duty, an unlinked pen or batch record and the one-animal
 *  form; never on a drench. Step 1's bullets are the one deferral rule's
 *  reasons in the crew's words (lib/vaccine-deferrals.ts REASON_BULLET); the
 *  'Not fit today' panel's hint is step 3. herd-vaccines-01-cadence (pa-23
 *  part 1) put the safety lines in the order of work: step 5's bullets, the
 *  leave-outs (6), the hour's watch while recording (7), the owed lists and
 *  camps (8), and a reminder under the title, shown open or closed.
 *  ``extraSteps`` appends after step 8 (none uses it: a later step goes in
 *  its place in the order, never as a second procedure).
 *  docs/field-workflows.md repeats it word for word. */
export function VaccinationGuide({ extraSteps }: { extraSteps?: ReactNode }) {
  const { t } = useLanguage();
  return (
    <details
      data-testid="vaccination-guide"
      className="rounded-lg border border-border bg-muted/40 p-3 text-sm"
    >
      <summary className="flex cursor-pointer flex-col gap-0.5">
        <span className="flex items-center gap-2 font-medium">
          <Syringe className="h-4 w-4" aria-hidden="true" />
          {t("health.vaxGuide.title")}
        </span>
        <span data-testid="vaccination-guide-reminder" className="text-xs text-muted-foreground">
          {t("health.vaxGuide.reminder")}
        </span>
      </summary>
      <ol className="mt-2 list-decimal space-y-1.5 pl-5">
        <li data-testid="vaccination-guide-step-1">
          <p>{t("health.vaxGuide.step1")}</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-5">
            {REASON_BULLETS.map((key) => (
              <li key={key} data-testid={`vaccination-guide-reason-${bulletSlug(key)}`}>
                {t(key)}
              </li>
            ))}
          </ul>
        </li>
        {LATER_STEPS.map((key, index) => {
          const bullets = STEP_BULLETS[key];
          return (
            <li key={key} data-testid={`vaccination-guide-step-${index + 2}`}>
              <p>{t(key)}</p>
              {bullets ? (
                <ul className="mt-1 list-disc space-y-0.5 pl-5">
                  {bullets.map((bullet) => (
                    <li key={bullet} data-testid={`vaccination-guide-${bulletSlug(bullet)}`}>
                      {t(bullet)}
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          );
        })}
        {extraSteps}
      </ol>
    </details>
  );
}
