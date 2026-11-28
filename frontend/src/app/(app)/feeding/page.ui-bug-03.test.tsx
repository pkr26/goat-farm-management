/**
 * ui-bug-03 (UI-019): fixing a pen's daily ration needs feeding.rations, no
 * longer feeding.manage. The FEEDER preset holds feeding.manage, so every
 * crew login saw the bucket card's "Daily ration" action and the empty-pen
 * ration list, and the API saved what they typed for every adult in the pen.
 *
 * The API now refuses them (403); here the controls follow the same rule.
 * The crew keeps the read-only "Fixed by farm" badge, and still records
 * dispensing.
 */

import { screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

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

/** The seeded presets' feeding-relevant bundles (backend app/permissions.py). */
const FEEDER = ["dashboard.view", "feeding.view", "feeding.manage", "buckets.view", "tasks.view", "tasks.complete"];
const MANAGER = [
  "dashboard.view",
  "animals.view",
  "buckets.view",
  "feeding.view",
  "feeding.manage",
  "feeding.rations",
  "finance.view",
  "tasks.view",
];

const shifts = (daily: number) => [
  { shift: "MORNING", pct: 40, kg: daily * 0.4, time: "6:30 AM" },
  { shift: "AFTERNOON", pct: 20, kg: daily * 0.2, time: "1:30 PM" },
  { shift: "NIGHT", pct: 40, kg: daily * 0.4, time: "7:30 PM" },
];

// 20 does in Breeding on the farm's fixed 1.6 kg/head.
const BREEDING_FIXED = {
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
};

// A fixed ration waiting in an empty Pregnancy A pen.
const IDLE_SETTING = {
  bucket: "PREGNANCY_EARLY",
  setting_kg_per_head: 1.9,
  setting_updated_at: "2026-11-24T05:30:00",
  archived_setting_kg_per_head: null,
  archived_setting_at: null,
  default_kg_per_head: 1.4,
  supplement_kg: null,
};

beforeEach(() => {
  server.use(
    http.get("/api/feeding/plan", () =>
      HttpResponse.json({
        lines: [BREEDING_FIXED],
        records: [],
        records_total: 0,
        records_limit: 200,
        dispensed_totals: [],
        ration_settings: [
          {
            bucket: "BREEDING",
            setting_kg_per_head: 1.6,
            setting_updated_at: "2026-11-24T05:30:00",
            archived_setting_kg_per_head: null,
            archived_setting_at: null,
            default_kg_per_head: 1.5,
            supplement_kg: null,
          },
          IDLE_SETTING,
        ],
      }),
    ),
    http.get("/api/feeding/recipes", () => HttpResponse.json({ recipes: [], allocation: [] })),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
  );
});

async function renderPlan() {
  renderWithProviders(<FeedingPage />);
  await screen.findAllByText("Maintenance 75:25");
}

describe("ui-bug-03: pen rations are the manager's, not the crew's", () => {
  it("gives a Feeder no Daily ration control and no empty-pen ration list", async () => {
    server.use(permissionsHandler(FEEDER));
    await renderPlan();

    expect(screen.queryAllByRole("button", { name: /^Daily ration/ })).toHaveLength(0);
    expect(screen.queryByTestId("ration-edit-BREEDING")).toBeNull();
    expect(screen.queryByTestId("ration-idle")).toBeNull();
    expect(screen.queryByText("Rations set for buckets with no animals today")).toBeNull();
    // The crew still sees which rations the farm fixed, and still records.
    expect(screen.getAllByTestId("ration-fixed").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Record dispensing" })).toBeInTheDocument();
  });

  it("gives the Farm Manager the Daily ration control and the empty-pen list", async () => {
    server.use(permissionsHandler(MANAGER));
    await renderPlan();

    expect(screen.getByRole("button", { name: "Daily ration — Breeding" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Daily ration — Pregnancy A" })).toBeInTheDocument();
    expect(screen.getByTestId("ration-idle-PREGNANCY_EARLY")).toHaveTextContent(
      "Fixed at 1.9 kg/head",
    );
  });

  it("gives the owner both", async () => {
    await renderPlan();
    expect(screen.getByRole("button", { name: "Daily ration — Breeding" })).toBeInTheDocument();
    expect(screen.getByTestId("ration-idle")).toBeInTheDocument();
  });

  it("lets a ration planner without crew rights set rations but not record dispensing", async () => {
    server.use(permissionsHandler(["feeding.view", "feeding.rations"]));
    await renderPlan();
    expect(screen.getByRole("button", { name: "Daily ration — Breeding" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Record dispensing" })).toBeNull();
  });
});
