/**
 * feeding-02 (be-feeding-purchases-2, fe-operations-1): the ration editor
 * edited a BUCKET setting from per-LINE rows. The creep row's Edit opened
 * "Daily ration — Recovery" pre-filled with the kids' 0.2 kg and saved it as
 * every lactating doe's ration; the buck row pre-filled base + supplement.
 *
 * Now there is one "Daily ration" action per bucket card. It pre-fills from
 * the farm's fixed amount (or the bucket's adult amount), previews the change
 * as heads × delta, resets through DELETE, and never offers creep or buck
 * rows as editable. Fixed lines carry a "Fixed by farm" badge (data-fixed)
 * and a warning when the fixed amount supplies under 85% of the dry-matter
 * need; creep rows say they follow the age ramp.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { toast } from "@/lib/toast";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { permissionsHandler, server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";
import { scoped } from "@/test/toast-scope";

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
    { shift: "MORNING", pct: 40, kg: daily * 0.4, time: "6:30 AM" },
    { shift: "AFTERNOON", pct: 20, kg: daily * 0.2, time: "1:30 PM" },
    { shift: "NIGHT", pct: 40, kg: daily * 0.4, time: "7:30 PM" },
  ];
}

type Line = Record<string, unknown> & { heads: number; kg_per_head: number };

function line(extra: Partial<Line> & Record<string, unknown>): Line {
  const heads = (extra.heads as number | undefined) ?? 1;
  const kg = (extra.kg_per_head as number | undefined) ?? 1;
  return {
    line_id: `${String(extra.bucket)}:${String(extra.recipe_code)}:${String(extra.segment)}`,
    allocation_id: `${String(extra.bucket)}:${String(extra.recipe_code)}`,
    segment: "ALL",
    recipe_name: "Maintenance 75:25",
    heads,
    kg_per_head: kg,
    daily_kg: heads * kg,
    shifts: shifts(heads * kg),
    creep_band: null,
    basis: "flat",
    mean_weight_kg: null,
    note: null,
    dm_kg_per_head: null,
    recipe_dm_pct: 60.15,
    dmi_target_kg_per_head: null,
    weaning_overdue: false,
    editable: true,
    setting_source: "default",
    setting_kg_per_head: null,
    setting_updated_at: null,
    automatic_kg_per_head: kg,
    supplement_kg: null,
    archived_setting_kg_per_head: null,
    archived_setting_at: null,
    ...extra,
  } as Line;
}

// A weighed lactating doe in Recovery (32 kg: 1.95 kg automatic) and her
// kids on the creep ramp.
const RECOVERY_DOE = line({
  bucket: "RECOVERY",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60:40",
  heads: 1,
  kg_per_head: 1.95,
  basis: "weight",
  mean_weight_kg: 32,
  recipe_dm_pct: 66.12,
  dm_kg_per_head: 1.289,
  dmi_target_kg_per_head: 1.28,
});
const RECOVERY_CREEP = line({
  bucket: "RECOVERY",
  recipe_code: "CREEP",
  recipe_name: "Creep feed",
  segment: "CREEP_BAND",
  creep_band: "31–45 d",
  heads: 2,
  kg_per_head: 0.2,
  recipe_dm_pct: 90,
  dm_kg_per_head: 0.18,
  editable: false,
});
// Weighed BREEDING: 20 does at 1.5 kg and 2 bucks at 2.0 + 0.5 kg.
const BREEDING_DOES = line({
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  segment: "FEMALE",
  heads: 20,
  kg_per_head: 1.5,
  basis: "weight",
  mean_weight_kg: 30,
  dm_kg_per_head: 0.902,
  dmi_target_kg_per_head: 0.9,
});
const BREEDING_BUCKS = line({
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  segment: "MALE",
  heads: 2,
  kg_per_head: 2.5,
  basis: "weight",
  mean_weight_kg: 40,
  dm_kg_per_head: 1.504,
  dmi_target_kg_per_head: 1.2,
  editable: false,
  supplement_kg: 0.5,
  note: "includes 0.5 kg breeding-season supplement",
});

function fixed(base: Line, kg: number, supplement = 0): Line {
  return {
    ...base,
    kg_per_head: kg + supplement,
    daily_kg: base.heads * (kg + supplement),
    shifts: shifts(base.heads * (kg + supplement)),
    basis: "flat",
    dm_kg_per_head: Math.round((kg + supplement) * Number(base.recipe_dm_pct) * 10) / 1000,
    setting_source: "override",
    setting_kg_per_head: kg,
    setting_updated_at: "2026-11-24T05:30:00",
  };
}

let settingsBodies: Record<string, unknown>[];
let deletes: string[];

function planHandler(lines: Line[]) {
  return http.get("/api/feeding/plan", () =>
    HttpResponse.json({
      lines,
      records: [],
      records_total: 0,
      records_limit: 200,
      dispensed_totals: [],
    }),
  );
}

beforeEach(() => {
  settingsBodies = [];
  deletes = [];
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  server.use(
    http.get("/api/feeding/recipes", () => HttpResponse.json({ recipes: [], allocation: [] })),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/feeding/settings", async ({ request }) => {
      settingsBodies.push((await request.json()) as Record<string, unknown>);
      return new HttpResponse(null, { status: 204 });
    }),
    http.delete("/api/feeding/settings/:bucket", ({ params }) => {
      deletes.push(String(params.bucket));
      return new HttpResponse(null, { status: 204 });
    }),
  );
});

async function renderPlan(lines: Line[]) {
  server.use(planHandler(lines));
  const user = userEvent.setup();
  renderWithProviders(<FeedingPage />);
  await screen.findAllByText(lines[0].recipe_name as string);
  return user;
}

async function openRation(user: ReturnType<typeof userEvent.setup>, bucketLabel: string) {
  await user.click(screen.getByRole("button", { name: `Daily ration — ${bucketLabel}` }));
  return screen.findByRole("dialog");
}

describe("feeding-02 bucket ration editor", () => {
  it("offers no per-row Edit: one bucket action, creep rows follow the age ramp", async () => {
    await renderPlan([BREEDING_DOES, BREEDING_BUCKS, RECOVERY_DOE, RECOVERY_CREEP]);
    expect(screen.queryAllByRole("button", { name: "Edit" })).toHaveLength(0);
    expect(screen.getAllByRole("button", { name: /^Daily ration — / })).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Daily ration — Breeding" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Daily ration — Recovery" })).toBeEnabled();
    // Desktop row and mobile card both say why the creep row has no editor.
    expect(screen.getAllByTestId("ration-creep-ramp")).toHaveLength(2);
    for (const hint of screen.getAllByTestId("ration-creep-ramp")) {
      expect(hint).toHaveTextContent("follows the age ramp");
    }
  });

  it("pre-fills Recovery from the does' amount, never the creep allowance", async () => {
    const user = await renderPlan([RECOVERY_DOE, RECOVERY_CREEP]);
    const dialog = await openRation(user, "Recovery");
    expect(within(dialog).getByText("Daily ration — Recovery")).toBeInTheDocument();
    const input = within(dialog).getByLabelText(/kg per head per day/);
    expect(input).toHaveValue(1.95);
    expect(dialog).toHaveTextContent("Fixes one daily amount for every animal in Recovery.");
    expect(dialog).toHaveTextContent("Kids still with their mothers are not included");
    // follow-up: the untouched pre-fill is not a choice — Save stays off
    // until the amount changes, so opening the dialog never fixes the bucket.
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled();
    await user.clear(input);
    await user.type(input, "2");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(settingsBodies).toEqual([{ bucket: "RECOVERY", daily_kg_per_head: 2 }]),
    );
    expect(toast.success).toHaveBeenCalledWith("Saved: Recovery is fixed at 2.0 kg/head (1 head).", scoped("feeding:ration"));
  });

  it("pre-fills Breeding from the does, not the buck line with its supplement", async () => {
    const user = await renderPlan([BREEDING_DOES, BREEDING_BUCKS]);
    const dialog = await openRation(user, "Breeding");
    expect(within(dialog).getByLabelText(/kg per head per day/)).toHaveValue(1.5);
    expect(dialog).toHaveTextContent(
      "Bucks get this amount plus their 0.5 kg breeding-season supplement.",
    );
  });

  it("pre-fills from the farm's fixed amount, not the line", async () => {
    const user = await renderPlan([fixed(BREEDING_DOES, 1.6), fixed(BREEDING_BUCKS, 1.6, 0.5)]);
    const dialog = await openRation(user, "Breeding");
    expect(within(dialog).getByLabelText(/kg per head per day/)).toHaveValue(1.6);
    expect(dialog).toHaveTextContent("Now fixed by the farm at 1.6 kg/head since 24 Nov 2026.");
  });

  it("previews the change as heads × delta for every line that follows the setting", async () => {
    const user = await renderPlan([BREEDING_DOES, BREEDING_BUCKS]);
    const dialog = await openRation(user, "Breeding");
    const input = within(dialog).getByLabelText(/kg per head per day/);
    await user.clear(input);
    await user.type(input, "1.8");
    const preview = within(dialog).getByTestId("ration-preview");
    expect(preview).toHaveTextContent("Maintenance 75:25 (Female): 20 head × 1.5 → 1.8 kg");
    expect(preview).toHaveTextContent("Maintenance 75:25 (Male): 2 head × 2.5 → 2.3 kg");
    // 20 × 0.3 + 2 × (−0.2) = +5.6 kg/day
    expect(preview).toHaveTextContent("Breeding total: +5.6 kg/day");
  });

  it("resets a fixed bucket through DELETE", async () => {
    const user = await renderPlan([fixed(BREEDING_DOES, 1.6), fixed(BREEDING_BUCKS, 1.6, 0.5)]);
    const dialog = await openRation(user, "Breeding");
    await user.click(within(dialog).getByRole("button", { name: "Reset to automatic" }));
    await waitFor(() => expect(deletes).toEqual(["BREEDING"]));
    expect(settingsBodies).toEqual([]);
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Breeding is back on the automatic ration (22 head).",
        scoped("feeding:ration"),
      ),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("offers no reset on an automatic bucket", async () => {
    const user = await renderPlan([BREEDING_DOES]);
    const dialog = await openRation(user, "Breeding");
    expect(within(dialog).queryByRole("button", { name: "Reset to automatic" })).toBeNull();
  });

  it("badges fixed lines and warns when the fixed amount is under 85% of the need", async () => {
    // 0.3 kg of 60:40 = 0.198 kg DM against a 0.49 kg target (40%).
    const starving = fixed(
      line({
        bucket: "FEMALE_KIDS",
        recipe_code: "LACTATING_60_40",
        recipe_name: "Lactating 60:40",
        heads: 6,
        kg_per_head: 0.75,
        basis: "weight",
        mean_weight_kg: 14,
        recipe_dm_pct: 66.12,
        dmi_target_kg_per_head: 0.49,
      }),
      0.3,
    );
    await renderPlan([starving, fixed(BREEDING_DOES, 1.6)]);
    const badges = screen.getAllByTestId("ration-fixed");
    // Two fixed lines, each on the desktop row and the mobile card.
    expect(badges).toHaveLength(4);
    for (const badge of badges) {
      expect(badge).toHaveAttribute("data-fixed", "true");
      expect(badge).toHaveTextContent("Fixed by farm");
    }
    const warnings = screen.getAllByTestId("ration-below-need");
    expect(warnings).toHaveLength(2);
    for (const warning of warnings) {
      expect(warning).toHaveAttribute("data-tone", "warning");
      expect(warning).toHaveTextContent("Fixed amount gives 40% of the dry-matter need");
    }
  });

  it("offers the archived legacy value back without applying it", async () => {
    const archived = {
      archived_setting_kg_per_head: 0.25,
      archived_setting_at: "2026-11-25T00:00:00",
    };
    const user = await renderPlan([
      { ...RECOVERY_DOE, ...archived },
      RECOVERY_CREEP,
    ]);
    const dialog = await openRation(user, "Recovery");
    const input = within(dialog).getByLabelText(/kg per head per day/);
    expect(input).toHaveValue(1.95);
    expect(dialog).toHaveTextContent("Before this update the farm had 0.25 kg/head fixed here.");
    await user.click(within(dialog).getByRole("button", { name: "Use 0.25 kg again" }));
    expect(input).toHaveValue(0.25);
    // The preview flags the archived (creep-sized) amount before it is saved.
    expect(within(dialog).getByTestId("ration-preview")).toHaveTextContent(
      "below the dry-matter need",
    );
    expect(settingsBodies).toEqual([]);
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(settingsBodies).toEqual([{ bucket: "RECOVERY", daily_kg_per_head: 0.25 }]),
    );
  });

  it("keeps a buck-only bucket resettable while it is fixed", async () => {
    const user = await renderPlan([fixed(BREEDING_BUCKS, 1.6, 0.5)]);
    const dialog = await openRation(user, "Breeding");
    expect(within(dialog).getByLabelText(/kg per head per day/)).toHaveValue(1.6);
    expect(within(dialog).getByRole("button", { name: "Reset to automatic" })).toBeEnabled();
  });

  it("treats a reset that finds nothing as already automatic", async () => {
    server.use(
      http.delete("/api/feeding/settings/:bucket", () =>
        HttpResponse.json({ detail: "No fixed ration is set for this bucket" }, { status: 404 }),
      ),
    );
    const user = await renderPlan([fixed(BREEDING_DOES, 1.6)]);
    const dialog = await openRation(user, "Breeding");
    await user.click(within(dialog).getByRole("button", { name: "Reset to automatic" }));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith("Breeding was already on the automatic ration.", scoped("feeding:ration")),
    );
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("hides the ration action from a view-only user", async () => {
    server.use(permissionsHandler(["feeding.view"]));
    await renderPlan([fixed(BREEDING_DOES, 1.6)]);
    expect(screen.queryAllByRole("button", { name: /^Daily ration/ })).toHaveLength(0);
    // The badge is information, not a control: viewers still see it.
    expect(screen.getAllByTestId("ration-fixed").length).toBeGreaterThan(0);
  });
});
