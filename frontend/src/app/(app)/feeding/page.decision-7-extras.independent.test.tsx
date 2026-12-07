/**
 * decision-7-extras, independent verification (round 1): the STEP_UP line and
 * the home kids' ALL line of MALE_KIDS:LACTATING_60_40 are ONE ration to
 * dispense (dispensing knows it by pen and recipe).
 *
 * - Feeding only the step-up males' share does not mark the ration done on
 *   either line; feeding both shares does, on both.
 * - A STEP_UP line alone is not called shared, and reads in Telugu.
 */

import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import te from "@/lib/i18n/te";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import FeedingPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/feeding",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

beforeAll(() => {
  Object.assign(window.HTMLElement.prototype, {
    hasPointerCapture: () => false,
    setPointerCapture: () => {},
    releasePointerCapture: () => {},
    scrollIntoView: () => {},
  });
});

function shifts(morning: number, afternoon: number, night: number) {
  return [
    { shift: "MORNING", pct: 40, kg: morning, time: "6:30 AM" },
    { shift: "AFTERNOON", pct: 20, kg: afternoon, time: "1:30 PM" },
    { shift: "NIGHT", pct: 40, kg: night, time: "7:30 PM" },
  ];
}

// Three bought males on their step-up: 1.30 kg each, 3.90 kg a day.
const STEP_UP_LINE = {
  line_id: "MALE_KIDS:LACTATING_60_40:stepup",
  allocation_id: "MALE_KIDS:LACTATING_60_40",
  segment: "STEP_UP",
  bucket: "MALE_KIDS",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60:40",
  heads: 3,
  kg_per_head: 1.3,
  daily_kg: 3.9,
  shifts: shifts(1.56, 0.78, 1.56),
  creep_band: null,
  basis: "weight",
  mean_weight_kg: 25,
  note: null,
  dm_kg_per_head: 0.86,
  recipe_dm_pct: 66.12,
  dmi_target_kg_per_head: 0.875,
  editable: true,
  setting_source: "default",
};

// One 70-day home kid: 0.75 kg a day.
const KID_LINE = {
  ...STEP_UP_LINE,
  line_id: "MALE_KIDS:LACTATING_60_40:all",
  segment: "ALL",
  heads: 1,
  kg_per_head: 0.75,
  daily_kg: 0.75,
  shifts: shifts(0.3, 0.15, 0.3),
  mean_weight_kg: 14,
  dm_kg_per_head: 0.496,
  dmi_target_kg_per_head: 0.49,
};

function totals(morning: number, afternoon: number, night: number) {
  return [
    { bucket: "MALE_KIDS", recipe_code: "LACTATING_60_40", shift: "MORNING", qty_kg: morning },
    { bucket: "MALE_KIDS", recipe_code: "LACTATING_60_40", shift: "AFTERNOON", qty_kg: afternoon },
    { bucket: "MALE_KIDS", recipe_code: "LACTATING_60_40", shift: "NIGHT", qty_kg: night },
  ];
}

function serve(lines: unknown[], dispensed: unknown[]) {
  server.use(
    http.get("/api/feeding/plan", () =>
      HttpResponse.json({
        lines,
        records: [],
        records_total: 0,
        records_limit: 200,
        dispensed_totals: dispensed,
        ration_settings: [],
      }),
    ),
    http.get("/api/feeding/recipes", () =>
      HttpResponse.json({
        recipes: [
          { id: 2, code: "LACTATING_60_40", name: "Lactating 60:40", description: null, lines: [] },
        ],
        allocation: [],
        acidifier_caution_buckets: [],
      }),
    ),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
  );
}

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

describe("decision-7-extras (independent): one ration across the STEP_UP and ALL lines", () => {
  it("is not done when only the step-up males' share was fed", async () => {
    serve([KID_LINE, STEP_UP_LINE], totals(1.56, 0.78, 1.56));
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    const cards = await screen.findAllByText(/Shared allocation recorded 3\.9 \/ 4\.65 kg/);
    // One phone card per line: both report the whole ration.
    expect(cards).toHaveLength(2);
    for (const card of cards) {
      expect(card).toHaveTextContent("shared across 2 segments");
      expect(card).not.toHaveTextContent("Done");
    }
  });

  it("is done on both lines once both shares were fed", async () => {
    serve([KID_LINE, STEP_UP_LINE], totals(1.86, 0.93, 1.86));
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    const cards = await screen.findAllByText(/Shared allocation recorded 4\.65 \/ 4\.65 kg/);
    expect(cards).toHaveLength(2);
    for (const card of cards) {
      expect(card).toHaveTextContent("· Done");
    }
  });

  it("does not call a lone step-up line shared, and labels it in Telugu", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    serve([STEP_UP_LINE], []);
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    const label = te["feeding.plan.segmentStepUp"];
    expect(label).toBeDefined();
    expect((await screen.findAllByText(new RegExp(escape(`(${label ?? ""})`)))).length).toBe(2);
    expect(screen.queryByText(/విభాగాలకు ఉమ్మడిగా/)).toBeNull();
    expect(screen.queryByText(/Moved in/)).toBeNull();
  });
});

function escape(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
