/**
 * herd-round-deferrals-and-spacing (F1, R16): 'Before you vaccinate', the
 * crew's one procedure, renders its steps in order with their test hooks,
 * every reason's step-1 bullet (one per REASON_BULLETS entry, each standing
 * for a DeferralReason), step 4's same-day actions, and the Telugu values.
 * herd-vaccines-01-cadence re-baseline (pa-23 part 1): eight steps in the
 * order of work; the camp sentence moved from step 6 to step 8
 * (vaccination-guide.herd-vaccines-01.test.tsx pins the new steps).
 */

import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { DEFERRAL_REASONS, REASON_BULLET, REASON_BULLETS } from "@/lib/vaccine-deferrals";
import { renderWithProviders } from "@/test/render";

import { VaccinationGuide } from "./vaccination-guide";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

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

describe("Before you vaccinate (P1)", () => {
  // herd-round-deferrals-and-spacing matrix: HRDS-F1
  it("shows the steps in order, every reason's bullet and step 4's same-day actions", () => {
    renderGuide();
    const guide = screen.getByTestId("vaccination-guide");
    expect(within(guide).getByText(en["health.vaxGuide.title"])).toBeInTheDocument();
    const steps = [1, 2, 3, 4, 5, 6, 7, 8].map((number) => screen.getByTestId(`vaccination-guide-step-${number}`));
    expect(steps[0]).toHaveTextContent(en["health.vaxGuide.step1"]);
    for (const [index, key] of (
      ["health.vaxGuide.step2", "health.vaxGuide.step3", "health.vaxGuide.step4",
        "health.vaxGuide.step5", "health.vaxGuide.step6", "health.vaxGuide.step7",
        "health.vaxGuide.step8"] as const
    ).entries()) {
      expect(steps[index + 1]).toHaveTextContent(en[key]);
    }
    // In order on the page.
    for (let index = 1; index < steps.length; index += 1) {
      expect(steps[index - 1]!.compareDocumentPosition(steps[index]!) & Node.DOCUMENT_POSITION_FOLLOWING)
        .toBeTruthy();
    }
    for (const key of REASON_BULLETS) {
      const slug = key.split(".").pop()!;
      expect(within(steps[0]!).getByTestId(`vaccination-guide-reason-${slug}`)).toHaveTextContent(en[key]);
    }
    // Every reason the server can send has its bullet on the page.
    for (const reason of DEFERRAL_REASONS) {
      const slug = REASON_BULLET[reason].split(".").pop()!;
      expect(screen.getByTestId(`vaccination-guide-reason-${slug}`), reason).toBeInTheDocument();
    }
    // Step 4: drench at once, isolate and report, tell the owner.
    expect(within(steps[3]!).getByTestId("vaccination-guide-step4Drench"))
      .toHaveTextContent(en["health.vaxGuide.step4Drench"]);
    expect(within(steps[3]!).getByTestId("vaccination-guide-step4Fever"))
      .toHaveTextContent("keep her apart, tell the owner at once");
    expect(within(steps[3]!).getByTestId("vaccination-guide-step4Other"))
      .toHaveTextContent(en["health.vaxGuide.step4Other"]);
    // Step 2 the heat line, step 8 the camp sentence.
    expect(steps[1]).toHaveTextContent("before 9-10 am in the hot months");
    expect(steps[7]).toHaveTextContent("At a government camp, open the review for that vaccine");
  });

  it("speaks Telugu", () => {
    renderGuide("te");
    expect(screen.getByTestId("vaccination-guide")).toHaveTextContent(te["health.vaxGuide.title"]!);
    expect(screen.getByTestId("vaccination-guide-step-3")).toHaveTextContent(te["health.vaxGuide.step3"]!);
    expect(screen.getByTestId("vaccination-guide-reason-notFit"))
      .toHaveTextContent(te["health.vaxGuide.reason.notFit"]!);
    expect(screen.getByTestId("vaccination-guide").textContent).not.toContain("Before you vaccinate");
  });
});
