/**
 * feeding-fu-05: quarantined does nursing or late in pregnancy eat the 60:40
 * on a plan line of their own (segment AMOUNT_CLASS) at the amount of the pen
 * named in `amount_class` (RECOVERY, PREGNANCY_LATE or DELIVERY), following
 * that pen's farm ration, never the quarantine pen's. The quarantine
 * dry-stover line counts its late-pregnant does (`late_pregnant_heads`).
 *
 * - The class line is labelled by its class pen, in English and Telugu.
 * - The stover line warns about the late-pregnant does, in both languages.
 * - The class line is in its class pen's Daily ration dialog (named with the
 *   pen it is fed in), not in the quarantine pen's, which says so; when the
 *   class pen has no card today its dialog is on the quarantine card.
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

// Two open does on quarantine day 10: 1.25 kg of 75:25.
const MAINTENANCE = line({
  bucket: "QUARANTINE",
  recipe_code: "MAINTENANCE_75_25",
  recipe_name: "Maintenance 75:25",
  heads: 2,
  kg_per_head: 1.25,
  recipe_dm_pct: 60.15,
  dm_kg_per_head: 0.752,
});

function classed(amountClass: string, heads: number, kg: number): Line {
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
  });
}

// A doe bought in kid nursing twins born there (RECOVERY's 1.9 kg) and two
// does past gestation day 100 (PREGNANCY_LATE's 1.8 kg).
const NURSING = classed("RECOVERY", 1, 1.9);
const LATE = classed("PREGNANCY_LATE", 2, 1.8);

// Day 2 of a batch: three does on the dry stover, one at gestation day 140.
const STOVER = line({
  bucket: "QUARANTINE",
  recipe_code: "DRY_ROUGHAGE_ONLY",
  recipe_name: "Dry roughage only (days 1–3, zero grain)",
  heads: 3,
  kg_per_head: 0.85,
  recipe_dm_pct: 88,
  dm_kg_per_head: 0.748,
  late_pregnant_heads: 1,
});

const RECOVERY_DOE = line({
  bucket: "RECOVERY",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60:40",
  heads: 3,
  kg_per_head: 1.9,
  recipe_dm_pct: 66.12,
  dm_kg_per_head: 1.256,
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

let settingsBodies: Record<string, unknown>[];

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

async function renderPage(lines: Line[], language: "en" | "te" = "en", settings = []) {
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
  await user.click(screen.getByRole("button", { name: `Daily ration — ${penLabel}` }));
  return screen.findByRole("dialog");
}

describe("feeding-fu-05: the quarantine amount-class lines", () => {
  it("labels each class line by its pen's amount, one doe and several, in English", async () => {
    await renderPage([MAINTENANCE, NURSING, LATE]);
    expect(en["feeding.plan.segmentClass.RECOVERY"]).toBe("Nursing does ({pen} amount)");
    expect(en["feeding.plan.segmentClass.PREGNANCY_LATE"]).toBe(
      "Late-pregnant does ({pen} amount)",
    );
    expect(en["feeding.plan.segmentClass.DELIVERY"]).toBe("Does near kidding ({pen} amount)");
    // One nursing doe: the singular, with the catalog's pen name.
    const nursing = fill(en["feeding.plan.segmentClass.RECOVERYOne"], {
      pen: enumLabel("bucket", "RECOVERY", "en"),
    });
    expect(nursing).toBe("Nursing doe (Recovery amount)");
    // Desktop row and mobile card.
    expect(screen.getAllByText(escape(`(${nursing})`))).toHaveLength(2);
    const late = fill(en["feeding.plan.segmentClass.PREGNANCY_LATE"], {
      pen: enumLabel("bucket", "PREGNANCY_LATE", "en"),
    });
    expect(late).toBe("Late-pregnant does (Pregnancy B amount)");
    expect(screen.getAllByText(escape(`(${late})`))).toHaveLength(2);
    // Three lines of one quarantine 60:40 ration... the maintenance line keeps
    // "all animals"; the two class lines share the 60:40 allocation.
    expect(screen.getAllByText(/shared across 2 segments/).length).toBeGreaterThan(0);
  });

  it("labels the class lines in Telugu, with the Telugu pen names", async () => {
    await renderPage([MAINTENANCE, NURSING, LATE, classed("DELIVERY", 3, 1.85)], "te");
    expect(te["feeding.plan.segmentClass.RECOVERY"]).toBe("పాలిచ్చే మేకలు ({pen} మోతాదు)");
    expect(te["feeding.plan.segmentClass.PREGNANCY_LATE"]).toBe(
      "చివరి దశ చూడి మేకలు ({pen} మోతాదు)",
    );
    expect(te["feeding.plan.segmentClass.DELIVERY"]).toBe("ఈతకు దగ్గరైన మేకలు ({pen} మోతాదు)");
    for (const [key, pen] of [
      ["feeding.plan.segmentClass.RECOVERYOne", "RECOVERY"],
      ["feeding.plan.segmentClass.PREGNANCY_LATE", "PREGNANCY_LATE"],
      ["feeding.plan.segmentClass.DELIVERY", "DELIVERY"],
    ] as const) {
      const label = fill(te[key] ?? "", { pen: enumLabel("bucket", pen, "te") });
      expect(await screen.findAllByText(escape(`(${label})`)), label).toHaveLength(2);
    }
    expect(screen.queryByText(/Nursing doe|Late-pregnant|near kidding/)).toBeNull();
  });

  it("warns under the dry-stover line about its late-pregnant does, in English", async () => {
    await renderPage([STOVER]);
    const notes = screen.getAllByTestId("plan-late-pregnant-rest");
    expect(notes).toHaveLength(2);
    const text = fill(en["feeding.plan.latePregnantRestOne"], { count: 1 });
    expect(text).toContain("day 100 or more");
    for (const note of notes) {
      expect(note).toHaveTextContent(text);
      expect(note).toHaveAttribute("data-tone", "warning");
    }
    expect(en["feeding.plan.latePregnantRest"]).toBe(
      "{count} late-pregnant does here (day 100 or more): watch for pregnancy toxaemia (dull, off feed, unsteady) and ask the vet whether they need concentrate on the rest days.",
    );
  });

  it("warns about several late-pregnant does in Telugu", async () => {
    await renderPage([{ ...STOVER, late_pregnant_heads: 2 }], "te");
    const notes = await screen.findAllByTestId("plan-late-pregnant-rest");
    expect(notes).toHaveLength(2);
    const text = fill(te["feeding.plan.latePregnantRest"] ?? "", { count: 2 });
    expect(text).toContain("చూడి విషరోగం");
    for (const note of notes) expect(note).toHaveTextContent(text);
  });

  it("shows no warning on a stover line without late-pregnant does", async () => {
    await renderPage([{ ...STOVER, late_pregnant_heads: null }, MAINTENANCE]);
    expect(screen.queryByTestId("plan-late-pregnant-rest")).toBeNull();
  });

  it("keeps the class lines out of the quarantine pen's dialog, and says so", async () => {
    const user = await renderPage([MAINTENANCE, NURSING, LATE]);
    const dialog = await openRation(user, "Quarantine");
    expect(dialog).toHaveTextContent(
      "Nursing and late-pregnant does here are not changed by it: they get their own pen's amount (Pregnancy B, Recovery), which is set on that pen's Daily ration.",
    );
    expect(dialog).not.toHaveTextContent("Nursing doe");
    expect(dialog).not.toHaveTextContent("Late-pregnant does");
    const input = within(dialog).getByLabelText(/kg per head per day/);
    expect(input).toHaveValue(1.25);
    await user.clear(input);
    await user.type(input, "1");
    const preview = within(dialog).getByTestId("ration-preview");
    expect(within(preview).getAllByTestId("ration-preview-line")).toHaveLength(1);
    expect(preview).toHaveTextContent("Maintenance 75:25 (all animals): 2 head × 1.25 → 1.0 kg");
    // 2 × −0.25: the class lines do not change.
    expect(preview).toHaveTextContent("Quarantine total: −0.5 kg/day");
  });

  it("edits the class pen's ration from the quarantine card when that pen has no card", async () => {
    const user = await renderPage([MAINTENANCE, NURSING]);
    // One button for the quarantine pen's own ration, one naming Recovery.
    expect(screen.getByRole("button", { name: "Daily ration — Recovery" })).toHaveTextContent(
      "Daily ration — Recovery",
    );
    const dialog = await openRation(user, "Recovery");
    expect(dialog).toHaveTextContent(
      "Quarantine — Lactating 60:40 (Nursing doe (Recovery amount)): 1.9 kg/head",
    );
    const input = within(dialog).getByLabelText(/kg per head per day/);
    expect(input).toHaveValue(1.9);
    await user.clear(input);
    await user.type(input, "2");
    const preview = within(dialog).getByTestId("ration-preview");
    expect(preview).toHaveTextContent(
      "Quarantine — Lactating 60:40 (Nursing doe (Recovery amount)): 1 head × 1.9 → 2.0 kg",
    );
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(settingsBodies).toEqual([{ bucket: "RECOVERY", daily_kg_per_head: 2 }]),
    );
  });

  it("joins the class line to its pen's own card dialog when that pen is on the plan", async () => {
    const user = await renderPage([MAINTENANCE, NURSING, RECOVERY_DOE]);
    expect(screen.getAllByRole("button", { name: "Daily ration — Recovery" })).toHaveLength(1);
    const dialog = await openRation(user, "Recovery");
    const input = within(dialog).getByLabelText(/kg per head per day/);
    await user.clear(input);
    await user.type(input, "2");
    const lines = within(dialog).getAllByTestId("ration-preview-line");
    expect(lines.map((row) => row.textContent)).toEqual([
      "Quarantine — Lactating 60:40 (Nursing doe (Recovery amount)): 1 head × 1.9 → 2.0 kg",
      "Lactating 60:40 (all animals): 3 head × 1.9 → 2.0 kg",
    ]);
    // 4 × 0.1
    expect(within(dialog).getByTestId("ration-preview")).toHaveTextContent(
      "Recovery total: +0.4 kg/day",
    );
  });

  it("badges a class line fixed by its pen's ration, and keeps the quarantine pen automatic", async () => {
    const user = await renderPage(
      [MAINTENANCE, fixedAt(NURSING, 2)],
      "en",
      // The RECOVERY setting is listed, but its dialog is on the quarantine
      // card, so it is not repeated among the empty pens.
      [
        {
          bucket: "RECOVERY",
          setting_kg_per_head: 2,
          setting_updated_at: "2026-12-01T05:30:00",
          archived_setting_kg_per_head: null,
          archived_setting_at: null,
          default_kg_per_head: 1.9,
          supplement_kg: null,
        },
      ] as never,
    );
    expect(screen.getAllByTestId("ration-fixed")).toHaveLength(2);
    expect(screen.queryByTestId("ration-idle-RECOVERY")).toBeNull();
    let dialog = await openRation(user, "Quarantine");
    expect(within(dialog).getByTestId("ration-status")).toHaveAttribute("data-fixed", "false");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    dialog = await openRation(user, "Recovery");
    expect(within(dialog).getByTestId("ration-status")).toHaveAttribute("data-fixed", "true");
    expect(within(dialog).getByLabelText(/kg per head per day/)).toHaveValue(2);
  });
});
