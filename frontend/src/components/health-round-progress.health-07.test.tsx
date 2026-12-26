/**
 * health-07 on the herd-round panel:
 * - a round with no kids' vaccine, gated by its own first-dose age (the June
 *   deworming round, from 2 months), says the kids it leaves out are too young
 *   for it, never "the kids' rounds give them" with an empty vaccine list;
 * - the no-albendazole mark names fenbendazole with the farm's second
 *   dewormer, and a female in the breeding pen with no pregnancy recorded (no
 *   gestation day) gets the breeding-pen wording, never "day null";
 * - a live-vaccine mark without a gestation day renders nothing.
 */

import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { HealthRoundOut, PregnancyNoteOut } from "@/api/generated/models";
import { LanguageProvider, LANGUAGE_STORAGE_KEY, translate, type TFn } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import { HealthRoundProgress, pregnancyNoteText } from "./health-round-progress";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/health",
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const round: HealthRoundOut = {
  task_id: 92,
  task_status: "PENDING",
  initialized: true,
  snapshot_at: "2027-06-01T00:30:00Z",
  required_components: ["Deworming"],
  total_targets: 1,
  excluded_targets: 0,
  covered_targets: 0,
  remaining_units: 1,
  available_additions: 0,
  quarantine_animals: 0,
  quarantine_joins_on_release: true,
  young_stock_animals: 3,
  young_stock_gap_components: ["Deworming"],
  young_stock_min_age_months: 2,
  limit: 50,
  offset: 0,
  targets: [],
};

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

function renderPanel(body: HealthRoundOut, language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  server.use(
    http.get("/api/health/rounds/92", () => HttpResponse.json(body)),
    http.get("/api/health/animals", () =>
      HttpResponse.json({ animals: [], total: 0, limit: 50, offset: 0 })),
  );
  return renderWithProviders(
    <LanguageProvider>
      <HealthRoundProgress taskId={92} component="" onComponentChange={vi.fn()} onCohortChange={vi.fn()} />
    </LanguageProvider>,
  );
}

afterEach(() => {
  localStorage.clear();
  document.documentElement.lang = "en";
});

describe("the too-young note of a round outside the kids' course (health-07)", () => {
  it("says the kids it leaves out are too young for it", async () => {
    renderPanel(round);
    const note = await screen.findByTestId("round-young-stock-note");
    expect(note).toHaveAttribute("data-note", "gap");
    expect(note).toHaveTextContent(fill(en["health.round.youngStockNoteTooYoung"], { count: 3, age: 2 }));
    expect(note.textContent).not.toMatch(/\{[a-z]+\}/);
    expect(note.textContent).not.toContain("give them ;");
  });

  it("has a one-kid form", async () => {
    renderPanel({ ...round, young_stock_animals: 1 });
    const note = await screen.findByTestId("round-young-stock-note");
    expect(note).toHaveTextContent(fill(en["health.round.youngStockNoteTooYoungOne"], { count: 1, age: 2 }));
  });

  it("reads in Telugu", async () => {
    renderPanel(round, "te");
    const note = await screen.findByTestId("round-young-stock-note");
    expect(note).toHaveTextContent(fill(te["health.round.youngStockNoteTooYoung"] ?? "missing", { count: 3, age: 2 }));
  });
});

describe("the no-albendazole mark (health-07)", () => {
  const t = (language: "en" | "te"): TFn => (key, vars) => translate(language, key, vars);
  const note = (overrides: Partial<PregnancyNoteOut>): PregnancyNoteOut => ({
    animal_id: 5,
    animal_tag: "B-5",
    gestation_day: 30,
    kind: "NO_BENZIMIDAZOLE",
    due_date: null,
    ...overrides,
  });

  it("names fenbendazole with the farm's second dewormer for a doe in early pregnancy", () => {
    const text = pregnancyNoteText(note({}), t("en"), "en");
    expect(text).toBe(fill(en["health.review.pregnantNoBenzimidazole"], { day: 30 }));
    expect(text).toContain("fenbendazole");
    expect(text).toContain("never fenbendazole alone");
    expect(text).not.toContain("ask the vet");
  });

  it("gives a female in the breeding pen with no pregnancy recorded the breeding-pen wording", () => {
    const text = pregnancyNoteText(note({ gestation_day: null }), t("en"), "en");
    expect(text).toBe(en["health.review.breedingNoAlbendazole"]);
    expect(text).not.toContain("null");
    expect(pregnancyNoteText(note({ gestation_day: null }), t("te"), "te")).toBe(
      te["health.review.breedingNoAlbendazole"],
    );
  });

  it("renders nothing for a live-vaccine mark without a gestation day", () => {
    expect(pregnancyNoteText(note({ kind: "LIVE_VACCINE", gestation_day: null }), t("en"), "en")).toBeNull();
  });
});
