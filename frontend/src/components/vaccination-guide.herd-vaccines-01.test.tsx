/**
 * herd-vaccines-01-cadence (pa-23 part 1, HV-F01, HV-F02): 'Before you
 * vaccinate' in the order of work. Eight steps: step 5 is the vaccinate step
 * with its seven handling bullets (cold chain, live vials, needles, sites,
 * the dose, sharps, a needle prick), step 6 the leave-outs after vaccinating,
 * step 7 recording while the goats are watched for an hour, step 8 the owed
 * lists and camps; the reminder under the title shows open or closed.
 */

import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en, { type MessageKey } from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { renderWithProviders } from "@/test/render";

import { VaccinationGuide } from "./vaccination-guide";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

const STEPS: readonly MessageKey[] = [
  "health.vaxGuide.step1",
  "health.vaxGuide.step2",
  "health.vaxGuide.step3",
  "health.vaxGuide.step4",
  "health.vaxGuide.step5",
  "health.vaxGuide.step6",
  "health.vaxGuide.step7",
  "health.vaxGuide.step8",
];
const STEP5: readonly MessageKey[] = [
  "health.vaxGuide.step5Cold",
  "health.vaxGuide.step5Live",
  "health.vaxGuide.step5Needle",
  "health.vaxGuide.step5Site",
  "health.vaxGuide.step5Dose",
  "health.vaxGuide.step5Sharps",
  "health.vaxGuide.step5NeedleStick",
];

function renderGuide(language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  return renderWithProviders(
    <LanguageProvider>
      <VaccinationGuide />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

describe("Before you vaccinate, in the order of work (herd-vaccines-01-cadence)", () => {
  it("renders eight steps in order, step 5's seven bullets under it, then the leave-outs", () => {
    renderGuide();
    const steps = STEPS.map((_key, index) => screen.getByTestId(`vaccination-guide-step-${index + 1}`));
    for (const [index, key] of STEPS.entries()) {
      expect(steps[index]).toHaveTextContent(en[key]);
    }
    for (let index = 1; index < steps.length; index += 1) {
      expect(steps[index - 1]!.compareDocumentPosition(steps[index]!) & Node.DOCUMENT_POSITION_FOLLOWING)
        .toBeTruthy();
    }
    const bullets = STEP5.map((key) =>
      within(steps[4]!).getByTestId(`vaccination-guide-${key.split(".").pop()}`),
    );
    for (const [index, key] of STEP5.entries()) {
      expect(bullets[index]).toHaveTextContent(en[key]);
      if (index > 0) {
        expect(bullets[index - 1]!.compareDocumentPosition(bullets[index]!) & Node.DOCUMENT_POSITION_FOLLOWING)
          .toBeTruthy();
      }
    }
    // The vaccinate step comes before the leave-outs, and recording after it.
    expect(steps[4]).toHaveTextContent("Never vaccinate a sick goat");
    expect(steps[5]).toHaveTextContent("leave out, with the reason, every listed goat you did not vaccinate");
    expect(steps[6]).toHaveTextContent("1 hour after the last injection");
    expect(steps[7]).toHaveTextContent("give the team the farm's own new needles, one for every goat");
    expect(screen.queryByTestId("vaccination-guide-step-9")).not.toBeInTheDocument();
  });

  it("shows the reminder under the title while the guide is closed", () => {
    renderGuide();
    const guide = screen.getByTestId("vaccination-guide");
    expect(guide).not.toHaveAttribute("open");
    const reminder = screen.getByTestId("vaccination-guide-reminder");
    expect(reminder).toBeVisible();
    expect(reminder).toHaveTextContent(
      "A new needle for every goat; watch the goats for 1 hour after the last injection.",
    );
    expect(guide.querySelector("summary")).toContainElement(reminder);
  });

  it("speaks Telugu in every step, bullet and the reminder", () => {
    renderGuide("te");
    for (const [index, key] of STEPS.entries()) {
      expect(screen.getByTestId(`vaccination-guide-step-${index + 1}`)).toHaveTextContent(te[key]!);
    }
    for (const key of STEP5) {
      expect(screen.getByTestId(`vaccination-guide-${key.split(".").pop()}`)).toHaveTextContent(te[key]!);
    }
    expect(screen.getByTestId("vaccination-guide-reminder")).toHaveTextContent(te["health.vaxGuide.reminder"]!);
    const text = screen.getByTestId("vaccination-guide").textContent ?? "";
    expect(text).not.toContain("needle");
    expect(text).not.toContain("Before you vaccinate");
  });
});
