/**
 * feeding-04 independent verification: kids still with their dam in
 * RECOVERY past weaning age come back from the API on a "61+ d" creep line
 * flagged `weaning_overdue`. The page must show the overdue-weaning note on
 * exactly that line, on both the desktop row and the below-md card, in the
 * crew's language (the server `note` is English), and leave every other
 * line's server note alone. An older server without the flag renders its
 * note verbatim.
 */

import { screen } from "@testing-library/react";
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

// The backend's WEANING_OVERDUE_NOTE (models/feed_rules.py), verbatim.
const SERVER_NOTE = "weaning overdue — complete the weaning duty";
const EN_NOTE = en["feeding.plan.weaningOverdue"];
const TE_NOTE = te["feeding.plan.weaningOverdue"] ?? "";
const BUCK_NOTE = "includes 0.5 kg breeding-season supplement";

function shifts(daily: number) {
  return [
    { shift: "MORNING", pct: 40, kg: daily * 0.4, time: "6:30 AM" },
    { shift: "AFTERNOON", pct: 20, kg: daily * 0.2, time: "1:30 PM" },
    { shift: "NIGHT", pct: 40, kg: daily * 0.4, time: "7:30 PM" },
  ];
}

function creepLine(band: string, heads: number, kg: number, extra: Record<string, unknown> = {}) {
  return {
    line_id: `RECOVERY:CREEP:creep:${band}`,
    allocation_id: "RECOVERY:CREEP",
    segment: "CREEP_BAND",
    bucket: "RECOVERY",
    recipe_code: "CREEP",
    recipe_name: "Creep feed",
    heads,
    kg_per_head: kg,
    daily_kg: heads * kg,
    shifts: shifts(heads * kg),
    creep_band: band,
    basis: "flat",
    mean_weight_kg: null,
    note: null,
    dm_kg_per_head: kg * 0.9,
    recipe_dm_pct: 90,
    dmi_target_kg_per_head: null,
    weaning_overdue: false,
    ...extra,
  };
}

// Two kids overdue for weaning (finding x-time-money-units-3 probe pen).
const OVERDUE = creepLine("61+ d", 2, 0.3, { note: SERVER_NOTE, weaning_overdue: true });
// A younger litter in the same pen: same physical creep allocation.
const YOUNG = creepLine("14–30 d", 2, 0.1);
// Their 40 kg mother, priced on her own weight: 2.40 kg as fed.
const DOE = {
  line_id: "RECOVERY:LACTATING_60_40:all",
  allocation_id: "RECOVERY:LACTATING_60_40",
  segment: "ALL",
  bucket: "RECOVERY",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60:40",
  heads: 1,
  kg_per_head: 2.4,
  daily_kg: 2.4,
  shifts: shifts(2.4),
  creep_band: null,
  basis: "weight",
  mean_weight_kg: 40,
  note: null,
  dm_kg_per_head: 1.587,
  recipe_dm_pct: 66.12,
  dmi_target_kg_per_head: 1.6,
  weaning_overdue: false,
};
const BUCK = {
  line_id: "BREEDING:MAINTENANCE_75_25:sex:M",
  allocation_id: "BREEDING:MAINTENANCE_75_25",
  segment: "MALE",
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  recipe_name: "Maintenance 75:25",
  heads: 1,
  kg_per_head: 2.0,
  daily_kg: 2.0,
  shifts: shifts(2),
  creep_band: null,
  basis: "flat",
  mean_weight_kg: null,
  note: BUCK_NOTE,
  dm_kg_per_head: 1.203,
  recipe_dm_pct: 60.15,
  dmi_target_kg_per_head: null,
  weaning_overdue: false,
};

function planHandler(lines: Record<string, unknown>[]) {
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

function renderPage(language: "en" | "te" = "en") {
  if (language === "te") localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
  return renderWithProviders(
    <LanguageProvider>
      <FeedingPage />
    </LanguageProvider>,
  );
}

/** The desktop row and the mobile card of the line whose segment is `band`. */
async function surfacesOf(band: string): Promise<{ row: HTMLElement; card: HTMLElement }> {
  const labels = await screen.findAllByText(`(${band})`, { exact: false });
  const rowLabel = labels.find((node) => node.closest("tr") !== null);
  const cardLabel = labels.find((node) => node.closest("tr") === null);
  expect(rowLabel).toBeDefined();
  expect(cardLabel).toBeDefined();
  const row = (rowLabel as HTMLElement).closest("tr") as HTMLElement;
  // The card's title paragraph sits directly inside the card container.
  const card = (cardLabel as HTMLElement).closest("p")?.parentElement as HTMLElement;
  expect(card).toBeTruthy();
  return { row, card };
}

function countText(container: HTMLElement, text: string): number {
  return (container.textContent ?? "").split(text).length - 1;
}

describe("FeedingPage overdue-weaning creep line (feeding-04)", () => {
  beforeEach(() => {
    server.use(
      http.get("/api/feeding/recipes", () => HttpResponse.json({ recipes: [], allocation: [] })),
    );
  });
  afterEach(() => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
  });

  it("keeps the English catalog text identical to the server's note", () => {
    expect(EN_NOTE).toBe(SERVER_NOTE);
  });

  it("has a real Telugu note that names the weaning duty the crew sees", () => {
    expect(TE_NOTE).not.toBe("");
    expect(TE_NOTE).not.toBe(EN_NOTE);
    expect(TE_NOTE).toMatch(/[ఀ-౿]/);
    expect(TE_NOTE).not.toMatch(/[A-Za-z]/);
    // The duty board labels WEANING "పాలు మాన్పించడం" (frontend-01: the old
    // "పాలు తొలగింపు" read as 'remove the milk'); the note must point at that
    // same duty, not a differently worded one.
    expect(enumLabel("taskCategory", "WEANING", "te")).toBe("పాలు మాన్పించడం");
    expect(TE_NOTE).toContain("పాలు మాన్పించే పని");
  });

  it("shows the note only on the overdue line, once per surface, in English", async () => {
    server.use(planHandler([DOE, YOUNG, OVERDUE, BUCK]));
    renderPage();
    const overdue = await surfacesOf("61+ d");
    const young = await surfacesOf("14–30 d");
    for (const surface of [overdue.row, overdue.card]) {
      expect(countText(surface, EN_NOTE)).toBe(1);
    }
    for (const surface of [young.row, young.card]) {
      expect(countText(surface, EN_NOTE)).toBe(0);
    }
    expect(screen.getAllByText(EN_NOTE)).toHaveLength(2);
    // Other lines keep their own server notes untouched.
    expect(screen.getAllByText(BUCK_NOTE)).toHaveLength(2);
    // Both creep segments share one physical allocation.
    expect(screen.getAllByText("shared across 2 segments", { exact: false }).length).toBe(4);
  });

  it("localizes the note on both surfaces in Telugu and never shows the English one", async () => {
    server.use(planHandler([DOE, YOUNG, OVERDUE, BUCK]));
    renderPage("te");
    const overdue = await surfacesOf("61+ d");
    expect(document.documentElement.lang).toBe("te");
    for (const surface of [overdue.row, overdue.card]) {
      expect(countText(surface, TE_NOTE)).toBe(1);
      expect(surface.textContent).not.toContain("weaning");
    }
    expect(await screen.findAllByText(TE_NOTE)).toHaveLength(2);
    expect(screen.queryByText(SERVER_NOTE)).not.toBeInTheDocument();
    const young = await surfacesOf("14–30 d");
    expect(countText(young.row, TE_NOTE)).toBe(0);
    expect(countText(young.card, TE_NOTE)).toBe(0);
  });

  it("follows the flag, not the server wording", async () => {
    server.use(
      planHandler([
        creepLine("61+ d", 3, 0.3, { note: "weaning late (server v2 wording)", weaning_overdue: true }),
      ]),
    );
    renderPage();
    expect(await screen.findAllByText(EN_NOTE)).toHaveLength(2);
    expect(screen.queryByText(/server v2 wording/)).not.toBeInTheDocument();
  });

  it("still shows the localized note when the flagged line carries no server note", async () => {
    server.use(planHandler([creepLine("61+ d", 2, 0.3, { note: null, weaning_overdue: true })]));
    renderPage("te");
    expect(await screen.findAllByText(TE_NOTE)).toHaveLength(2);
  });

  it("renders an older server's unflagged note verbatim", async () => {
    const legacy: Record<string, unknown> = creepLine("61+ d", 2, 0.3, { note: SERVER_NOTE });
    delete legacy.weaning_overdue;
    server.use(planHandler([legacy]));
    renderPage("te");
    expect(await screen.findAllByText(SERVER_NOTE)).toHaveLength(2);
    expect(screen.queryByText(TE_NOTE)).not.toBeInTheDocument();
  });

  it("shows no overdue note when no line is flagged", async () => {
    server.use(planHandler([DOE, YOUNG, creepLine("46–60 d", 2, 0.3), BUCK]));
    renderPage();
    await surfacesOf("46–60 d");
    expect(screen.queryByText(EN_NOTE)).not.toBeInTheDocument();
    expect(screen.getAllByText(BUCK_NOTE)).toHaveLength(2);
  });
});
