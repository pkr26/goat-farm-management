/**
 * feeding-fu-05, independent verification of the feeding page.
 *
 * Quarantined does nursing or late in pregnancy eat the 60:40 on lines of
 * their own (segment AMOUNT_CLASS) at another pen's amount, following that
 * pen's farm ration. Beyond the implementer's own tests:
 *
 * - a quarantine pen whose every adult line is a class line keeps its own
 *   fixed ration reachable (it can still be reset), and no class pen's
 *   ration is mistaken for it;
 * - the class pen's ration, edited from the quarantine card, resets that
 *   pen and never the quarantine pen;
 * - with both pens fixed, each dialog opens on its own pen's amount;
 * - the late-pregnant note: Telugu one-doe form, English several, none at 0;
 * - the plural class labels in Telugu, on the desktop row and the phone card.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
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

type Line = Record<string, unknown> & { heads: number; kg_per_head: number };

function line(extra: Record<string, unknown> & { heads: number; kg_per_head: number }): Line {
  const daily = Math.round(extra.heads * extra.kg_per_head * 1000) / 1000;
  return {
    line_id: `${String(extra.bucket)}:${String(extra.recipe_code)}:all`,
    allocation_id: `${String(extra.bucket)}:${String(extra.recipe_code)}`,
    segment: "ALL",
    daily_kg: daily,
    shifts: shifts(daily),
    creep_band: null,
    basis: "flat",
    mean_weight_kg: null,
    note: null,
    dm_kg_per_head: null,
    dmi_target_kg_per_head: null,
    weaning_overdue: false,
    editable: true,
    setting_source: "default",
    setting_kg_per_head: null,
    setting_updated_at: null,
    automatic_kg_per_head: extra.kg_per_head,
    supplement_kg: null,
    archived_setting_kg_per_head: null,
    archived_setting_at: null,
    amount_class: null,
    late_pregnant_heads: null,
    ...extra,
  } as Line;
}

function classed(amountClass: string, heads: number, kg: number, extra = {}): Line {
  return line({
    line_id: `QUARANTINE:LACTATING_60_40:class:${amountClass}`,
    allocation_id: "QUARANTINE:LACTATING_60_40",
    segment: "AMOUNT_CLASS",
    amount_class: amountClass,
    bucket: "QUARANTINE",
    recipe_code: "LACTATING_60_40",
    recipe_name: "Lactating 60:40",
    heads,
    kg_per_head: kg,
    recipe_dm_pct: 66.12,
    dm_kg_per_head: Math.round(kg * 661.2) / 1000,
    editable: false,
    ...extra,
  });
}

const MAINTENANCE = line({
  bucket: "QUARANTINE",
  recipe_code: "MAINTENANCE_75_25",
  recipe_name: "Maintenance 75:25",
  heads: 2,
  kg_per_head: 1.25,
  recipe_dm_pct: 60.15,
  dm_kg_per_head: 0.752,
});

const STOVER = line({
  bucket: "QUARANTINE",
  recipe_code: "DRY_ROUGHAGE_ONLY",
  recipe_name: "Dry roughage only (days 1–3, zero grain)",
  heads: 4,
  kg_per_head: 0.85,
  recipe_dm_pct: 88,
  dm_kg_per_head: 0.748,
});

function fixedAt(base: Line, kg: number): Line {
  const daily = Math.round(base.heads * kg * 1000) / 1000;
  return {
    ...base,
    kg_per_head: kg,
    daily_kg: daily,
    shifts: shifts(daily),
    setting_source: "override",
    setting_kg_per_head: kg,
    setting_updated_at: "2026-12-01T05:30:00",
  };
}

function settingRow(bucket: string, kg: number, defaultKg: number) {
  return {
    bucket,
    setting_kg_per_head: kg,
    setting_updated_at: "2026-12-01T05:30:00",
    archived_setting_kg_per_head: null,
    archived_setting_at: null,
    default_kg_per_head: defaultKg,
    supplement_kg: null,
  };
}

let settingsBodies: Record<string, unknown>[];
let resetBuckets: string[];

function servePlan(lines: Line[], rationSettings: Record<string, unknown>[] = []) {
  server.use(
    http.get("/api/feeding/plan", () =>
      HttpResponse.json({
        lines,
        records: [],
        records_total: 0,
        records_limit: 200,
        dispensed_totals: [],
        ration_settings: rationSettings,
      }),
    ),
  );
}

beforeEach(() => {
  settingsBodies = [];
  resetBuckets = [];
  server.use(
    http.get("/api/feeding/recipes", () =>
      HttpResponse.json({ recipes: [], allocation: [], acidifier_caution_buckets: [] }),
    ),
    http.get("/api/feeding/records", () =>
      HttpResponse.json({ records: [], total: 0, limit: 50, offset: 0 }),
    ),
    http.post("/api/feeding/settings", async ({ request }) => {
      settingsBodies.push((await request.json()) as Record<string, unknown>);
      return new HttpResponse(null, { status: 204 });
    }),
    http.delete("/api/feeding/settings/:bucket", ({ params }) => {
      resetBuckets.push(String(params.bucket));
      return new HttpResponse(null, { status: 204 });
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

function fill(template: string, vars: Record<string, string | number>): string {
  return template.replace(/\{(\w+)\}/g, (_match, name: string) => String(vars[name]));
}

async function renderPage(
  lines: Line[],
  language: "en" | "te" = "en",
  settings: Record<string, unknown>[] = [],
) {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  servePlan(lines, settings);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <FeedingPage />
    </LanguageProvider>,
  );
  await screen.findAllByText(String(lines[0].recipe_name), { exact: false });
  return user;
}

async function openRation(user: ReturnType<typeof userEvent.setup>, penLabel: string) {
  const buttons = screen.getAllByRole("button", { name: `Daily ration — ${penLabel}` });
  expect(buttons).toHaveLength(1);
  await user.click(buttons[0]);
  return screen.findByRole("dialog");
}

describe("feeding-fu-05 (independent): the quarantine pen's own ration stays reachable", () => {
  it("keeps a fixed quarantine ration resettable when every adult there is a class line", async () => {
    const user = await renderPage(
      [classed("RECOVERY", 1, 1.9), classed("DELIVERY", 2, 1.85)],
      "en",
      [settingRow("QUARANTINE", 1.0, 1.25)],
    );
    // The quarantine pen's fixed ration feeds nobody today, but it is still
    // on the page, with its reset, and it is never a class pen's ration.
    const dialog = await openRation(user, "Quarantine");
    expect(within(dialog).getByTestId("ration-status")).toHaveAttribute("data-fixed", "true");
    expect(dialog).not.toHaveTextContent("Nursing doe");
    expect(dialog).not.toHaveTextContent("near kidding");
    await user.click(within(dialog).getByRole("button", { name: "Reset to automatic" }));
    await waitFor(() => expect(resetBuckets).toEqual(["QUARANTINE"]));
    expect(settingsBodies).toEqual([]);
  });

  it("offers each class pen without a card of its own on the quarantine card", async () => {
    await renderPage([MAINTENANCE, classed("RECOVERY", 1, 1.9), classed("DELIVERY", 2, 1.85)]);
    for (const pen of ["Quarantine", "Recovery", "Delivery"]) {
      expect(screen.getAllByRole("button", { name: `Daily ration — ${pen}` })).toHaveLength(1);
    }
    // No pen offers a dialog for the one the doe is in instead of her class.
    expect(screen.queryByRole("button", { name: "Daily ration — Pregnancy B" })).toBeNull();
  });
});

describe("feeding-fu-05 (independent): the class pen's ration from the quarantine card", () => {
  it("resets the class pen, never the quarantine pen", async () => {
    const user = await renderPage(
      [MAINTENANCE, fixedAt(classed("RECOVERY", 1, 1.9), 2.2)],
      "en",
      [settingRow("RECOVERY", 2.2, 1.9)],
    );
    const dialog = await openRation(user, "Recovery");
    expect(within(dialog).getByTestId("ration-status")).toHaveAttribute("data-fixed", "true");
    expect(within(dialog).getByLabelText(/kg per head per day/)).toHaveValue(2.2);
    await user.click(within(dialog).getByRole("button", { name: "Reset to automatic" }));
    await waitFor(() => expect(resetBuckets).toEqual(["RECOVERY"]));
  });

  it("opens each pen's dialog on its own fixed amount when both are fixed", async () => {
    const user = await renderPage(
      [fixedAt(MAINTENANCE, 1.0), fixedAt(classed("RECOVERY", 1, 1.9), 2.2)],
      "en",
      [settingRow("QUARANTINE", 1.0, 1.25), settingRow("RECOVERY", 2.2, 1.9)],
    );
    let dialog = await openRation(user, "Quarantine");
    expect(within(dialog).getByLabelText(/kg per head per day/)).toHaveValue(1);
    expect(within(dialog).getByTestId("ration-status")).toHaveTextContent("1.0");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    dialog = await openRation(user, "Recovery");
    expect(within(dialog).getByLabelText(/kg per head per day/)).toHaveValue(2.2);
    // Neither pen is listed as empty: both have animals that follow them.
    expect(screen.queryByTestId("ration-idle")).toBeNull();
  });
});

describe("feeding-fu-05 (independent): the late-pregnant note and labels", () => {
  it("uses the one-doe form in Telugu", async () => {
    await renderPage([{ ...STOVER, late_pregnant_heads: 1 }], "te");
    const notes = await screen.findAllByTestId("plan-late-pregnant-rest");
    expect(notes).toHaveLength(2);
    const text = fill(te["feeding.plan.latePregnantRestOne"] ?? "", { count: 1 });
    expect(text).toContain("చూడి విషరోగం");
    expect(text).not.toContain("{");
    for (const note of notes) expect(note).toHaveTextContent(text);
    expect(screen.queryByText(/late-pregnant/)).toBeNull();
  });

  it("uses the several-does form in English", async () => {
    await renderPage([{ ...STOVER, late_pregnant_heads: 3 }]);
    const notes = screen.getAllByTestId("plan-late-pregnant-rest");
    const text = fill(en["feeding.plan.latePregnantRest"], { count: 3 });
    expect(text).toMatch(/^3 late-pregnant does here \(day 100 or more\)/);
    for (const note of notes) expect(note).toHaveTextContent(text);
  });

  it("shows no note for a zero count", async () => {
    await renderPage([{ ...STOVER, late_pregnant_heads: 0 }]);
    expect(screen.queryByTestId("plan-late-pregnant-rest")).toBeNull();
  });

  it("labels several nursing does in Telugu with the Telugu pen name", async () => {
    await renderPage([MAINTENANCE, classed("RECOVERY", 2, 1.9)], "te");
    const label = fill(te["feeding.plan.segmentClass.RECOVERY"] ?? "", {
      pen: enumLabel("bucket", "RECOVERY", "te"),
    });
    expect(label).toBe("పాలిచ్చే మేకలు (కోలుకునే దశ మోతాదు)");
    expect(await screen.findAllByText(escape(`(${label})`))).toHaveLength(2);
  });
});
