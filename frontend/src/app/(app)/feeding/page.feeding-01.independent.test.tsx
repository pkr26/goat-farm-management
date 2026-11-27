/**
 * feeding-01 independent verification: every plan line shows the dry matter
 * its as-fed ration carries ("approx. 1.32 kg dry matter, 4.0% of body
 * weight"), on both the desktop table and the below-md cards, in English and
 * Telugu. The share of body weight appears only on a weighed line with a
 * mean; an older server without the dry-matter fields renders as before.
 */

import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider, LANGUAGE_STORAGE_KEY } from "@/lib/i18n";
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
    { shift: "MORNING", pct: 40, kg: daily * 0.4, time: "6:30 AM" },
    { shift: "AFTERNOON", pct: 20, kg: daily * 0.2, time: "1:30 PM" },
    { shift: "NIGHT", pct: 40, kg: daily * 0.4, time: "7:30 PM" },
  ];
}

// 33 kg lactating doe: 33 x 4.0% = 1.32 kg DM / 0.6612 -> 2.00 kg as fed.
const WEIGHED_RECOVERY = {
  line_id: "RECOVERY:LACTATING_60_40:all",
  allocation_id: "RECOVERY:LACTATING_60_40",
  segment: "ALL",
  bucket: "RECOVERY",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Lactating 60:40",
  heads: 3,
  kg_per_head: 2.0,
  daily_kg: 6.0,
  shifts: shifts(6),
  creep_band: null,
  basis: "weight",
  mean_weight_kg: 33,
  note: null,
  dm_kg_per_head: 1.322,
  recipe_dm_pct: 66.12,
  dmi_target_kg_per_head: 1.32,
};

// 46 kg buck: 2.30 kg + 0.5 kg supplement = 2.80 kg x 0.6015 = 1.684 kg DM.
const WEIGHED_BUCK = {
  line_id: "BREEDING:MAINTENANCE_75_25:sex:M",
  allocation_id: "BREEDING:MAINTENANCE_75_25",
  segment: "MALE",
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  recipe_name: "Maintenance 75:25",
  heads: 1,
  kg_per_head: 2.8,
  daily_kg: 2.8,
  shifts: shifts(2.8),
  creep_band: null,
  basis: "weight",
  mean_weight_kg: 46,
  note: "includes 0.5 kg breeding-season supplement",
  dm_kg_per_head: 1.684,
  recipe_dm_pct: 60.15,
  dmi_target_kg_per_head: 1.38,
};

const CREEP = {
  line_id: "RECOVERY:CREEP:creep:31–45 d",
  allocation_id: "RECOVERY:CREEP",
  segment: "CREEP_BAND",
  bucket: "RECOVERY",
  recipe_code: "CREEP",
  recipe_name: "Creep feed",
  heads: 2,
  kg_per_head: 0.2,
  daily_kg: 0.4,
  shifts: shifts(0.4),
  creep_band: "31–45 d",
  basis: "flat",
  mean_weight_kg: null,
  note: null,
  dm_kg_per_head: 0.18,
  recipe_dm_pct: 90,
  dmi_target_kg_per_head: null,
};

// A response from a server that predates the dry-matter fields.
const LEGACY = {
  line_id: "FEMALE_KIDS:LACTATING_60_40:all",
  allocation_id: "FEMALE_KIDS:LACTATING_60_40",
  segment: "ALL",
  bucket: "FEMALE_KIDS",
  recipe_code: "LACTATING_60_40",
  recipe_name: "Legacy 60:40",
  heads: 4,
  kg_per_head: 1.0,
  daily_kg: 4.0,
  shifts: shifts(4),
  creep_band: null,
  basis: "flat",
  mean_weight_kg: null,
  note: null,
};

const ZERO_DM = {
  ...LEGACY,
  line_id: "MALE_KIDS:FATTENING_50_50:all",
  allocation_id: "MALE_KIDS:FATTENING_50_50",
  bucket: "MALE_KIDS",
  recipe_code: "FATTENING_50_50",
  recipe_name: "Zero 50:50",
  dm_kg_per_head: 0,
  recipe_dm_pct: 70.1,
  dmi_target_kg_per_head: null,
};

// Weight basis without a mean: dry matter only, never "NaN%" or "Infinity%".
const WEIGHT_NO_MEAN = {
  ...LEGACY,
  line_id: "FOUNDATION:LACTATING_60_40:all",
  allocation_id: "FOUNDATION:LACTATING_60_40",
  bucket: "FOUNDATION",
  recipe_name: "Grower 60:40",
  kg_per_head: 1.05,
  daily_kg: 4.2,
  shifts: shifts(4.2),
  basis: "weight",
  mean_weight_kg: null,
  dm_kg_per_head: 0.694,
  recipe_dm_pct: 66.12,
  dmi_target_kg_per_head: null,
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

function renderPage() {
  return renderWithProviders(
    <LanguageProvider>
      <FeedingPage />
    </LanguageProvider>,
  );
}

/** A note renders once on the desktop row and once on the mobile card. */
async function expectOnBothSurfaces(text: string) {
  const matches = await screen.findAllByText(text);
  expect(matches).toHaveLength(2);
  expect(matches.filter((node) => node.closest("tr") !== null)).toHaveLength(1);
  expect(matches.filter((node) => node.closest("tr") === null)).toHaveLength(1);
}

function desktopRow(recipeName: string): HTMLElement {
  const cell = screen
    .getAllByText(recipeName, { exact: false })
    .find((node) => node.closest("tr") !== null);
  expect(cell).toBeDefined();
  return (cell as HTMLElement).closest("tr") as HTMLElement;
}

describe("FeedingPage dry-matter notes (feeding-01)", () => {
  beforeEach(() => {
    server.use(
      http.get("/api/feeding/recipes", () => HttpResponse.json({ recipes: [], allocation: [] })),
    );
  });
  afterEach(() => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    document.documentElement.lang = "en";
  });

  it("shows dry matter and its share of body weight on weighed lines, on both surfaces", async () => {
    server.use(planHandler([WEIGHED_RECOVERY, WEIGHED_BUCK, CREEP]));
    renderPage();

    await expectOnBothSurfaces("approx. 1.32 kg dry matter, 4.0% of body weight");
    // The buck's dry matter includes his supplement, and both notes show.
    await expectOnBothSurfaces("approx. 1.68 kg dry matter, 3.7% of body weight");
    await expectOnBothSurfaces("includes 0.5 kg breeding-season supplement");
    // A creep line has no weight basis: dry matter alone.
    await expectOnBothSurfaces("approx. 0.18 kg dry matter");

    const recovery = desktopRow("Lactating 60:40");
    const notes = within(recovery)
      .getAllByText(/scaled from mean|dry matter/)
      .map((node) => node.textContent);
    // The weight hint comes first, then the dry matter it carries.
    expect(notes).toEqual([
      "scaled from mean 33.0 kg",
      "approx. 1.32 kg dry matter, 4.0% of body weight",
    ]);
    // The as-fed kg the feeder dispenses is still the headline number.
    expect(within(recovery).getAllByRole("cell")[3]).toHaveTextContent("2");
    expect(within(desktopRow("Creep feed")).queryByText(/of body weight/)).not.toBeInTheDocument();
  });

  it("renders as before for a server without dry-matter fields or with none to show", async () => {
    server.use(planHandler([LEGACY, ZERO_DM, WEIGHT_NO_MEAN]));
    renderPage();

    expect((await screen.findAllByText(/Legacy 60:40/)).length).toBeGreaterThan(0);
    expect(within(desktopRow("Legacy 60:40")).queryByText(/dry matter/)).not.toBeInTheDocument();
    expect(within(desktopRow("Zero 50:50")).queryByText(/dry matter/)).not.toBeInTheDocument();
    // Weight basis but no mean: dry matter only, never a NaN/Infinity share.
    await expectOnBothSurfaces("approx. 0.69 kg dry matter");
    expect(screen.queryByText(/NaN|Infinity|of body weight/)).not.toBeInTheDocument();
  });

  it("renders both dry-matter notes in Telugu with no English left over", async () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, "te");
    server.use(planHandler([WEIGHED_RECOVERY, CREEP]));
    renderPage();

    await expectOnBothSurfaces("సుమారు 1.32 కి.గ్రా పొడి పదార్థం, దేహ బరువులో 4.0%");
    await expectOnBothSurfaces("సుమారు 0.18 కి.గ్రా పొడి పదార్థం");
    expect(document.documentElement.lang).toBe("te");
    expect(screen.queryByText(/dry matter|of body weight/)).not.toBeInTheDocument();
  });
});
