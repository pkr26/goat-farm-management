/**
 * ui-bug-03 (UI-019), independent tester: the Daily ration control and the
 * empty-pen ration list follow feeding.rations, never feeding.manage.
 *
 * Aims at what the implementer's file does not pin: the Telugu crew screen,
 * a pen on the automatic ration (not only a fixed one), a read-only viewer,
 * a crew role that is not the seeded Feeder, and a ration planner without
 * crew rights actually resetting an empty pen's ration (the request reaches
 * the API, and a crew login never sends one).
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider } from "@/lib/i18n";
import { permissionsHandler, server } from "@/test/msw-server";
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

const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view", "tasks.complete"];
/** A crew role the owner built by hand: crew rights, not the FEEDER preset. */
const NIGHT_CREW = ["feeding.view", "feeding.manage"];
const VIEWER = ["dashboard.view", "feeding.view", "buckets.view", "finance.view"];
const PLANNER = ["feeding.view", "feeding.rations"];

const shifts = (daily: number) => [
  { shift: "MORNING", pct: 40, kg: daily * 0.4, time: "6:30 AM" },
  { shift: "AFTERNOON", pct: 20, kg: daily * 0.2, time: "1:30 PM" },
  { shift: "NIGHT", pct: 40, kg: daily * 0.4, time: "7:30 PM" },
];

function line(overrides: Record<string, unknown>) {
  return {
    bucket: "BREEDING",
    line_id: "BREEDING:MAINTENANCE_75_25:FEMALE",
    allocation_id: "BREEDING:MAINTENANCE_75_25",
    segment: "FEMALE",
    recipe_code: "MAINTENANCE_75_25",
    recipe_name: "Maintenance 75:25",
    heads: 20,
    kg_per_head: 1.6,
    daily_kg: 32,
    shifts: shifts(32),
    creep_band: null,
    basis: "flat",
    mean_weight_kg: 30,
    note: null,
    dm_kg_per_head: 0.962,
    recipe_dm_pct: 60.15,
    dmi_target_kg_per_head: 0.9,
    weaning_overdue: false,
    editable: true,
    setting_source: "override",
    setting_kg_per_head: 1.6,
    setting_updated_at: "2026-11-24T05:30:00",
    automatic_kg_per_head: 1.5,
    supplement_kg: null,
    archived_setting_kg_per_head: null,
    archived_setting_at: null,
    ...overrides,
  };
}

/** 20 does in Breeding on the farm's fixed 1.6 kg/head. */
const BREEDING_FIXED = line({});
/** 12 dry does in Resting on the automatic ration: nothing fixed. */
const RESTING_AUTO = line({
  bucket: "RESTING",
  line_id: "RESTING:DRY_ROUGHAGE:FEMALE",
  allocation_id: "RESTING:DRY_ROUGHAGE",
  recipe_code: "DRY_ROUGHAGE",
  recipe_name: "Dry roughage",
  heads: 12,
  kg_per_head: 1.2,
  daily_kg: 14.4,
  shifts: shifts(14.4),
  setting_source: "default",
  setting_kg_per_head: null,
  setting_updated_at: null,
  automatic_kg_per_head: 1.2,
});

const SETTINGS = [
  {
    bucket: "BREEDING",
    setting_kg_per_head: 1.6,
    setting_updated_at: "2026-11-24T05:30:00",
    archived_setting_kg_per_head: null,
    archived_setting_at: null,
    default_kg_per_head: 1.5,
    supplement_kg: null,
  },
  // A ration fixed for the Pregnancy A pen, empty today.
  {
    bucket: "PREGNANCY_EARLY",
    setting_kg_per_head: 1.9,
    setting_updated_at: "2026-11-24T05:30:00",
    archived_setting_kg_per_head: null,
    archived_setting_at: null,
    default_kg_per_head: 1.4,
    supplement_kg: null,
  },
];

let settingsCalls: string[];

beforeEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
  settingsCalls = [];
  server.use(
    http.get("/api/feeding/plan", () =>
      HttpResponse.json({
        lines: [BREEDING_FIXED, RESTING_AUTO],
        records: [],
        records_total: 0,
        records_limit: 200,
        dispensed_totals: [],
        ration_settings: SETTINGS,
      }),
    ),
    http.get("/api/feeding/recipes", () => HttpResponse.json({ recipes: [], allocation: [] })),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/feeding/settings", () => {
      settingsCalls.push("POST");
      return new HttpResponse(null, { status: 204 });
    }),
    http.delete("/api/feeding/settings/:bucket", ({ params }) => {
      settingsCalls.push(`DELETE ${String(params.bucket)}`);
      return new HttpResponse(null, { status: 204 });
    }),
  );
});

afterEach(() => {
  localStorage.removeItem(LANGUAGE_STORAGE_KEY);
});

async function renderPlan(language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  renderWithProviders(
    <LanguageProvider>
      <FeedingPage />
    </LanguageProvider>,
  );
  await screen.findAllByText("Maintenance 75:25");
}

function expectNoRationControls() {
  expect(screen.queryByTestId("ration-edit-BREEDING")).toBeNull();
  expect(screen.queryByTestId("ration-edit-RESTING")).toBeNull();
  expect(screen.queryByTestId("ration-edit-PREGNANCY_EARLY")).toBeNull();
  expect(screen.queryByTestId("ration-idle")).toBeNull();
  expect(screen.queryByTestId("ration-idle-PREGNANCY_EARLY")).toBeNull();
}

describe("ui-bug-03 independent: who sees the pen ration controls", () => {
  it("gives the Telugu Feeder the fixed badge but no ration control or empty-pen list", async () => {
    server.use(permissionsHandler(FEEDER));
    await renderPlan("te");

    expectNoRationControls();
    expect(screen.queryAllByRole("button", { name: /రోజువారీ మేత/ })).toHaveLength(0);
    expect(screen.queryByText("ఈ రోజు మేకలు లేని దొడ్ల మేత మోతాదులు")).toBeNull();
    // The read-only badge, in Telugu, on the fixed Breeding line only.
    const badges = screen.getAllByTestId("ration-fixed");
    expect(badges.length).toBeGreaterThan(0);
    for (const badge of badges) expect(badge).toHaveTextContent("ఫారం నిర్ణయించింది");
  });

  it("hides the control from the crew on an automatic pen too, not only on a fixed one", async () => {
    server.use(permissionsHandler(NIGHT_CREW));
    await renderPlan();

    expectNoRationControls();
    expect(screen.queryAllByRole("button", { name: /^Daily ration/ })).toHaveLength(0);
    // The crew still records what was fed.
    expect(screen.getByRole("button", { name: "Record dispensing" })).toBeInTheDocument();
    expect(settingsCalls).toEqual([]);
  });

  it("gives a read-only viewer neither ration controls nor crew actions", async () => {
    server.use(permissionsHandler(VIEWER));
    await renderPlan();

    expectNoRationControls();
    expect(screen.queryByRole("button", { name: "Record dispensing" })).toBeNull();
    expect(screen.getAllByTestId("ration-fixed").length).toBeGreaterThan(0);
  });

  it("gives a ration planner the control on every editable pen, automatic ones included", async () => {
    server.use(permissionsHandler(PLANNER));
    await renderPlan();

    expect(screen.getByTestId("ration-edit-BREEDING")).toBeInTheDocument();
    expect(screen.getByTestId("ration-edit-RESTING")).toBeInTheDocument();
    expect(screen.getByTestId("ration-idle-PREGNANCY_EARLY")).toHaveTextContent(
      "Fixed at 1.9 kg/head",
    );
  });

  it("lets a ration planner without crew rights reset an empty pen's ration", async () => {
    server.use(permissionsHandler(PLANNER));
    const user = userEvent.setup();
    await renderPlan();

    const idle = screen.getByTestId("ration-idle-PREGNANCY_EARLY");
    await user.click(within(idle).getByTestId("ration-edit-PREGNANCY_EARLY"));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Reset to automatic" }));
    await waitFor(() => expect(settingsCalls).toEqual(["DELETE PREGNANCY_EARLY"]));
  });
});
