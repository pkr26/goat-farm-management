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

/** The steps after step 1, in the procedure's order. */
const LATER_STEPS: readonly MessageKey[] = [
  "health.vaxGuide.step2",
  "health.vaxGuide.step3",
  "health.vaxGuide.step4",
  "health.vaxGuide.step5",
  "health.vaxGuide.step6",
];

/** Step 4's same-day actions. */
const STEP4_BULLETS: readonly MessageKey[] = [
  "health.vaxGuide.step4Drench",
  "health.vaxGuide.step4Fever",
  "health.vaxGuide.step4Other",
];

/** herd-round-deferrals-and-spacing (R16): the crew's one procedure, 'Before
 *  you vaccinate' (P1), on every vaccine surface: a herd round, a batch duty,
 *  a goat's own duty, an unlinked pen or batch record and the one-animal
 *  form; never on a drench. Step 1's bullets are the one deferral rule's
 *  reasons in the crew's words (lib/vaccine-deferrals.ts REASON_BULLET); the
 *  'Not fit today' panel's hint is step 3. Later clusters' safety lines
 *  (pa-23 part 1) go in as more steps through ``extraSteps``, never as a
 *  second procedure. docs/field-workflows.md repeats it word for word. */
export function VaccinationGuide({ extraSteps }: { extraSteps?: ReactNode }) {
  const { t } = useLanguage();
  return (
    <details
      data-testid="vaccination-guide"
      className="rounded-lg border border-border bg-muted/40 p-3 text-sm"
    >
      <summary className="flex cursor-pointer items-center gap-2 font-medium">
        <Syringe className="h-4 w-4" aria-hidden="true" />
        {t("health.vaxGuide.title")}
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
        {LATER_STEPS.map((key, index) => (
          <li key={key} data-testid={`vaccination-guide-step-${index + 2}`}>
            <p>{t(key)}</p>
            {key === "health.vaxGuide.step4" ? (
              <ul className="mt-1 list-disc space-y-0.5 pl-5">
                {STEP4_BULLETS.map((bullet) => (
                  <li key={bullet} data-testid={`vaccination-guide-${bulletSlug(bullet)}`}>
                    {t(bullet)}
                  </li>
                ))}
              </ul>
            ) : null}
          </li>
        ))}
        {extraSteps}
      </ol>
    </details>
  );
}
