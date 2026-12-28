/**
 * frontend-04 independent verification (round 1): the purchase batch dialog's
 * open quarantine schedule, end to end from GET /api/purchases/{id}
 * (fe-i18n-telugu-1).
 *
 * The schedule rows are QuarantineScheduleTaskOut: unlike TaskOut they carry
 * no purchase_batch_id, so the batch label can only come from title_args.
 * The dialog shows one batch, so the label must name THAT batch on every row,
 * in English and in Telugu, and never a second one.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LANGUAGE_STORAGE_KEY, LanguageProvider, translate } from "@/lib/i18n";
import { server } from "@/test/msw-server";
import { renderWithProviders } from "@/test/render";

import PurchasesPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/purchases",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/toast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const ARRIVAL = "2030-01-01";
const BATCH_ID = 27;

const BATCH = {
  id: BATCH_ID,
  date: ARRIVAL,
  supplier: "Sharma Goat Farm",
  count: 10,
  avg_age_months: 8,
  avg_weight_kg: 18.5,
  total_price: 90000,
  notes: null,
  animals_created: 0,
  open_tasks: 16,
};

// quarantine-v2 re-baseline: backend/app/models/helpers.py QUARANTINE_STEPS'
// scheduled steps, HS included: (day, category, key, English title).
const PROTOCOL: [number, string, string, string][] = [
  [1, "QUARANTINE", "quarantine_arrival_inspection", "Day 1: after rest in shade with water: temperature, weight, FAMACHA, body score and teeth of every goat; skin, mouth, lumps, feet; footbath"],
  [1, "QUARANTINE", "quarantine_dung_sample", "Day 1: before any drench, one pooled dung sample from 10 goats (every goat if fewer; note the tags) for worm, fluke and coccidia eggs; quarantine dung goes to its own heap"],
  [1, "QUARANTINE", "quarantine_rest", "Days 1–3: rest — stover to appetite, electrolyte or jaggery water; feed what the feeding plan shows"],
  [4, "DEWORMING", "quarantine_deworm", "Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel"],
  [4, "VACCINE", "quarantine_et_dose1", "Day 4: ET + TT dose 1, 2 ml under the skin of the neck, in the same handling as the drench"],
  [5, "QUARANTINE", "quarantine_liver_tonic", "Days 5–9: liver tonic in water + Vitamin AD3E injection"],
  [11, "VACCINE", "quarantine_ppr_vaccine", "Day 11: PPR vaccine (live), 1 ml under the skin, for the goats listed — fitness check first; the vet supervises"],
  [11, "VACCINE", "quarantine_goat_pox_vaccine", "Day 11: Goat Pox vaccine (live), 1 ml under the skin on the other side of the neck, for the goats listed: males and females under 3 months"],
  [11, "VACCINE", "quarantine_fmd_vaccine", "Day 11: FMD dose 1 (killed), 1 ml deep in the neck muscle, for the goats listed — only a fever or a sick goat waits"],
  [18, "QUARANTINE", "quarantine_dung_counts", "Day 18: a dung sample from each goat drenched 14 or more days ago, in her own numbered pot, to the lab for a worm egg count"],
  [18, "VACCINE", "quarantine_hs_vaccine", "Day 18: HS dose 1 (killed), 1 ml under the skin, for the goats listed"],
  [25, "VACCINE", "quarantine_et_booster", "Day 25: ET + TT booster, 2 ml under the skin, for the goats listed (their first dose is 14 or more days old)"],
  [30, "QUARANTINE", "quarantine_vet_visit", "Day 30: vet visit — brucellosis blood test of every female 6 months+ and breeding male; scan every female 3 months+; eyelid and body score; check the males are still penned apart"],
  [39, "VACCINE", "quarantine_fmd_booster", "Day 39: FMD booster, 1 ml deep in the neck muscle, for the goats listed (their first dose is 21 or more days old)"],
  [39, "VACCINE", "quarantine_hs_booster", "Day 39: HS dose 2 (killed), 1 ml under the skin, for the goats listed"],
  [45, "BUCKET_MOVE", "quarantine_release", "Day 45: 10% zinc sulfate footbath → release to FOUNDATION"],
];

function dueOn(day: number): string {
  const date = new Date(`${ARRIVAL}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + day - 1);
  return date.toISOString().slice(0, 10);
}

/** QuarantineScheduleTaskOut exactly: id, title, title_key, title_args,
 * due_date, status, category, and nothing else. */
const SCHEDULE = PROTOCOL.map(([day, category, key, title], index) => ({
  id: 300 + index,
  title: `[Batch #${BATCH_ID}] ${title}`,
  title_key: key,
  title_args: { batch_id: BATCH_ID, day, due_date: dueOn(day) },
  due_date: dueOn(day),
  status: "PENDING",
  category,
}));

beforeEach(() => {
  server.use(
    http.get("/api/purchases", () => HttpResponse.json({ batches: [BATCH], total: 1, limit: 50, offset: 0 })),
    http.get(`/api/purchases/${BATCH_ID}`, () =>
      HttpResponse.json({
        batch: BATCH,
        animals: [],
        tasks: SCHEDULE,
        animals_total: 0,
        animals_limit: 100,
        animals_offset: 0,
      }),
    ),
  );
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.lang = "en";
});

async function openSchedule(language: "en" | "te"): Promise<string[]> {
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
  const user = userEvent.setup();
  renderWithProviders(
    <LanguageProvider>
      <PurchasesPage />
    </LanguageProvider>,
  );
  const row = (await screen.findByText(`#${BATCH_ID}`)).closest("tr") as HTMLElement;
  await user.click(within(row).getByRole("button", { name: translate(language, "purchases.table.view") }));
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByText(translate(language, "purchases.detail.openTasks", { count: 16 }));
  return within(dialog)
    .getAllByRole("row")
    .slice(1)
    .map((tableRow) => within(tableRow).getAllByRole("cell")[1]?.textContent ?? "")
    .filter((text) => text !== "");
}

describe("purchase batch schedule names its batch from title_args (frontend-04, independent)", () => {
  // quarantine-v2 re-baseline: the protocol v2's 16 scheduled steps.
  it("labels all sixteen schedule rows with this batch in Telugu", async () => {
    const titles = await openSchedule("te");
    expect(titles).toHaveLength(16);
    for (const title of titles) {
      expect(title.startsWith(`[బ్యాచ్ #${BATCH_ID}] రోజు`), title).toBe(true);
      expect(title.match(/\[బ్యాచ్ #/g), title).toHaveLength(1);
      expect(title).not.toMatch(/Batch|Day \d|\{\w+\}/);
    }
    expect(new Set(titles).size).toBe(16);
  });

  it("labels all sixteen schedule rows with this batch in English", async () => {
    const titles = await openSchedule("en");
    expect(titles).toHaveLength(16);
    for (const title of titles) {
      expect(title.startsWith(`[Batch #${BATCH_ID}] Day`), title).toBe(true);
      expect(title.match(/\[Batch #/g), title).toHaveLength(1);
    }
    // Lines without an intentional label fix read exactly as the backend wrote
    // them (quarantine-v2: the arrival check and the drench show their whole
    // instruction, which the backend's column shortens).
    const SHORTENED = new Set(["quarantine_arrival_inspection", "quarantine_deworm", "quarantine_release"]);
    for (const row of SCHEDULE.filter((item) => !SHORTENED.has(item.title_key))) {
      expect(titles).toContain(row.title);
    }
  });
});
