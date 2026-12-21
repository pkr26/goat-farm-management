/**
 * health-08-worm-checks, verification round 3 repair: the round panel's first
 * line on a worm check.
 *
 * A pen's record through a herd round writes the round's dose for every goat
 * its review lists (the review cannot leave a listed goat out). The panel's
 * general explainer says "Record each required component for every listed
 * animal", which on a worm check is a whole-pen drench: the register deworms
 * only the goats and pens its rules pick (Q8, CAL-DEWORMING). So a worm check
 * (the three WORM_CHECK_ROUND_KEYS) opens with its own explainer: deworm only
 * the goats the rules pick, and exclude the goats checked and not dewormed
 * BEFORE their pen is recorded. Every other round, and a panel given no key,
 * keeps the general explainer word for word.
 * The Telugu strings await the owner's native-speaker review.
 */

import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY, translate, type Language } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress } from "./health-round-progress";
import { WORM_CHECK_ROUND_KEYS } from "./worm-check-guide";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const round: HealthRoundOut = {
  task_id: 93,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2027-08-01T00:30:00Z",
  required_components: ["Deworming"],
  total_targets: 3,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 3,
  available_additions: 0,
  quarantine_animals: 0,
  quarantine_joins_on_release: true,
  young_stock_animals: 0,
  young_stock_gap_components: [],
  young_stock_min_age_months: null,
  limit: 50,
  offset: 0,
  targets: [],
};

function renderPanel(roundKey: string | null | undefined, language: Language) {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(
    http.get("/api/health/rounds/93", () => HttpResponse.json(round)),
    http.get("/api/health/animals", () => HttpResponse.json({ animals: [], total: 0, limit: 50, offset: 0 })),
  );
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress
        taskId={93}
        component=""
        roundKey={roundKey}
        onComponentChange={vi.fn()}
        onCohortChange={vi.fn()}
      />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.clear();
  document.documentElement.lang = "en";
});

/** The words that put the exclusions before a pen's record, in each language. */
const ORDER: Record<Language, { exclude: string; beforeRecord: string }> = {
  en: { exclude: "exclude with a reason", beforeRecord: "Before you record a pen" },
  te: { exclude: "కారణంతో లిస్టు నుంచి తీసివేయండి", beforeRecord: "దొడ్డి నమోదు చేసే ముందు" },
};

describe("a worm check's panel opens with its own explainer (round 3)", () => {
  for (const language of ["en", "te"] as const) {
    it.each([...WORM_CHECK_ROUND_KEYS])(
      `%s: deworm only the goats the rules pick, the exclusions before the pen's record (${language})`,
      async (key) => {
        renderPanel(key, language);
        // The progress line comes with the round's answer; the explainer is
        // above it.
        await screen.findByText(
          translate(language, "health.round.progress", { covered: 0, total: 3, excluded: 0, remaining: 3 }),
        );
        const explainer = screen.getByTestId("round-explainer");
        expect(explainer).toHaveAttribute("data-note", "worm-check");
        const text = explainer.textContent ?? "";
        expect(text).toBe(translate(language, "health.round.explainerWormCheck"));
        expect(text).not.toBe(translate(language, "health.round.explainer"));
        const before = text.indexOf(ORDER[language].beforeRecord);
        expect(before, text).toBeGreaterThan(-1);
        expect(text.indexOf(ORDER[language].exclude), text).toBeGreaterThan(before);
      },
    );
  }

  it("never tells the crew to record every listed goat", () => {
    const english = en["health.round.explainerWormCheck"];
    expect(english).toContain("deworm only the goats the rules pick");
    expect(english).not.toMatch(/for every listed animal/i);
    expect(english).toContain("a pen's record marks every goat it still lists as dewormed");
    const telugu = te["health.round.explainerWormCheck"] ?? "";
    expect(telugu).toContain("నియమాలు ఎంచిన మేకలకు మాత్రమే నులిపురుగుల మందు");
    expect(telugu).not.toContain("లిస్టులోని ప్రతి మేకకు అవసరమైన ప్రతి భాగాన్ని నమోదు చేయండి");
  });
});

describe("every other round keeps the general explainer (round 3)", () => {
  for (const language of ["en", "te"] as const) {
    it.each([undefined, null, "", "fmd_vaccination_round", "famacha_round", "young_stock_first_dose_round"])(
      `%s (${language})`,
      async (key) => {
        renderPanel(key, language);
        await screen.findByText(
          translate(language, "health.round.progress", { covered: 0, total: 3, excluded: 0, remaining: 3 }),
        );
        const explainer = screen.getByTestId("round-explainer");
        expect(explainer).toHaveAttribute("data-note", "general");
        expect(explainer.textContent).toBe(translate(language, "health.round.explainer"));
      },
    );
  }
});
