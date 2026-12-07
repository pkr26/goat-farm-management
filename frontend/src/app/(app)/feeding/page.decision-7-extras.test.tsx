/**
 * decision-7-extras (UI decision 7): males over 90 days moved into Male kids
 * (bought males after quarantine) eat the 60:40 mix for their first 14 days on
 * a plan line of their own, segment STEP_UP, before the finisher.
 *
 * - The line is labelled in English and Telugu (it used to fall back to "all
 *   animals", the same words as the home kids' line beside it).
 * - Dispensing knows the ration by pen and recipe, so the over-plan check
 *   measures against the STEP_UP and the ALL lines of MALE_KIDS:LACTATING_60_40
 *   together.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
import en from "@/lib/i18n/en";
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

function shifts(daily: number) {
  return [
    { shift: "MORNING", pct: 40, kg: Math.round(daily * 400) / 1000, time: "6:30 AM" },
    { shift: "AFTERNOON", pct: 20, kg: Math.round(daily * 200) / 1000, time: "1:30 PM" },
    { shift: "NIGHT", pct: 40, kg: Math.round(daily * 400) / 1000, time: "7:30 PM" },
  ];
}

// Three bought males, 25 kg, on day 1 of their step-up: 1.30 kg of 60:40 each
// (3.90 kg a day, 1.56 kg in the morning).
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
  shifts: shifts(3.9),
  creep_band: null,
  basis: "weight",
  mean_weight_kg: 25,
  note: null,
  dm_kg_per_head: 0.86,
  recipe_dm_pct: 66.12,
  dmi_target_kg_per_head: 0.875,
  editable: true,
};

// One 70-day home kid, 14 kg: 0.75 kg of 60:40 (0.30 kg in the morning).
const KID_LINE = {
  ...STEP_UP_LINE,
  line_id: "MALE_KIDS:LACTATING_60_40:all",
  segment: "ALL",
  heads: 1,
  kg_per_head: 0.75,
  daily_kg: 0.75,
  shifts: shifts(0.75),
  mean_weight_kg: 14,
  dm_kg_per_head: 0.496,
  dmi_target_kg_per_head: 0.49,
};

let dispenseBodies: Record<string, unknown>[];

beforeEach(() => {
  dispenseBodies = [];
  server.use(
    http.get("/api/feeding/plan", () =>
      HttpResponse.json({
        lines: [KID_LINE, STEP_UP_LINE],
        records: [],
        records_total: 0,
        records_limit: 200,
        dispensed_totals: [],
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
    http.post("/api/feeding/dispense", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      dispenseBodies.push(body);
      return HttpResponse.json(
        {
          id: 50,
          date: String(body.date),
          shift: String(body.shift),
          bucket: String(body.bucket),
          recipe_code: String(body.recipe_code),
          qty_kg: Number(body.qty_kg),
          created_at: "2026-12-07T01:00:00",
          created_by_id: 1,
          voided_at: null,
          void_reason: null,
          replaced_by_id: null,
        },
        { status: 201 },
      );
    }),
  );
});

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  document.documentElement.lang = "en";
});

function escape(text: string): RegExp {
  return new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
}

describe("decision-7-extras: the Male kids step-up line", () => {
  it("labels the STEP_UP line apart from the home kids' line, in English", async () => {
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    const label = en["feeding.plan.segmentStepUp"];
    expect(label).toBe("Moved in (first 14 days: step-up before the finisher)");
    expect((await screen.findAllByText(escape(`(${label})`))).length).toBeGreaterThan(0);
    // The home kid keeps "all animals"; the step-up line no longer reads so.
    expect(screen.getAllByText(escape(`(${en["feeding.plan.segmentAll"]})`)).length).toBeGreaterThan(0);
    // The two lines are one ration (allocation).
    expect(screen.getAllByText(/shared across 2 segments/).length).toBeGreaterThan(0);
    // The rotation note says what a moved-in male eats.
    expect(
      screen.getByText(
        /A male over 3 months moved into Male kids eats the frame-builder mix for his first 14 days there, then the fattening mix\./,
      ),
    ).toBeInTheDocument();
  });

  it("labels the STEP_UP line in Telugu", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    const label = te["feeding.plan.segmentStepUp"];
    expect(label).toBe("కొత్తగా చేరినవి (మొదటి 14 రోజులు: దాణా క్రమంగా పెంచాలి)");
    expect((await screen.findAllByText(escape(`(${label})`))).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Moved in/)).not.toBeInTheDocument();
  });

  it("checks a dispense against the STEP_UP and ALL lines of the ration together", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <LanguageProvider>
        <FeedingPage />
      </LanguageProvider>,
    );
    // Morning plan: 1.56 + 0.30 = 1.86 kg; 1.5 x 1.86 = 2.79 kg. Either line
    // alone (2.34 or 0.45 kg) would ask about 2.7 kg.
    await user.click(await screen.findByRole("button", { name: "Record dispensing" }));
    let dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "2.7");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    await waitFor(() => expect(dispenseBodies).toHaveLength(1));
    expect(dispenseBodies[0]).toMatchObject({
      bucket: "MALE_KIDS",
      recipe_code: "LACTATING_60_40",
      shift: "MORNING",
      qty_kg: 2.7,
    });
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Record dispensing" })).toBeNull(),
    );

    await user.click(screen.getByRole("button", { name: "Record dispensing" }));
    dialog = await screen.findByRole("dialog", { name: "Record dispensing" });
    await user.type(within(dialog).getByLabelText("Quantity (kg) *"), "2.9");
    await user.click(within(dialog).getByRole("button", { name: "Record" }));
    expect(await within(dialog).findByTestId("dispense-over-plan")).toBeInTheDocument();
    expect(dispenseBodies).toHaveLength(1);
  });
});
