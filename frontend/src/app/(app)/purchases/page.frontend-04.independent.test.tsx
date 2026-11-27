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
  open_tasks: 11,
};

// backend/app/models/helpers.py _QUARANTINE_PROTOCOL: (day, category, key, English title).
const PROTOCOL: [number, string, string, string][] = [
  [
    1,
    "QUARANTINE",
    "quarantine_arrival_inspection",
    "Day 0–1: arrival inspection — dehydration (skin tent/gums), injuries, lameness, temperature; isolate sick immediately; handle quarantine animals LAST (dedicated boots/tools)",
  ],
  [1, "QUARANTINE", "quarantine_rest", "Days 1–3: rest, electrolyte/jaggery water, dry roughage only, zero grain"],
  [4, "DEWORMING", "quarantine_deworm", "Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC"],
  [5, "QUARANTINE", "quarantine_liver_tonic", "Days 5–9: liver tonic in water + Vitamin AD3E injection"],
  [10, "VACCINE", "quarantine_ppr_vaccine", "Day 10: vaccinate PPR (live viral, SC)"],
  [
    13,
    "QUARANTINE",
    "quarantine_fecal_exam",
    "Day 13: fecal/dung sample exam — confirm day-4 deworm efficacy (record result as a FECAL_EXAM health event)",
  ],
  [20, "VACCINE", "quarantine_et_tetanus_vaccine", "Day 20: vaccinate ET + Tetanus (toxoid, SC)"],
  [30, "VACCINE", "quarantine_goat_pox_vaccine", "Day 30: vaccinate Goat Pox (live viral, SC)"],
  [30, "QUARANTINE", "quarantine_prerelease_review", "Day 30: fecal recheck + clinical review before release"],
  [40, "VACCINE", "quarantine_fmd_vaccine", "Day 40: vaccinate FMD (killed, SC)"],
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
  await within(dialog).findByText(translate(language, "purchases.detail.openTasks", { count: 11 }));
  return within(dialog)
    .getAllByRole("row")
    .slice(1)
    .map((tableRow) => within(tableRow).getAllByRole("cell")[1]?.textContent ?? "")
    .filter((text) => text !== "");
}

describe("purchase batch schedule names its batch from title_args (frontend-04, independent)", () => {
  it("labels all eleven schedule rows with this batch in Telugu", async () => {
    const titles = await openSchedule("te");
    expect(titles).toHaveLength(11);
    for (const title of titles) {
      expect(title.startsWith(`[బ్యాచ్ #${BATCH_ID}] రోజు`), title).toBe(true);
      expect(title.match(/\[బ్యాచ్ #/g), title).toHaveLength(1);
      expect(title).not.toMatch(/Batch|Day \d|\{\w+\}/);
    }
    expect(new Set(titles).size).toBe(11);
  });

  it("labels all eleven schedule rows with this batch in English", async () => {
    const titles = await openSchedule("en");
    expect(titles).toHaveLength(11);
    for (const title of titles) {
      expect(title.startsWith(`[Batch #${BATCH_ID}] Day`), title).toBe(true);
      expect(title.match(/\[Batch #/g), title).toHaveLength(1);
    }
    // Lines without an intentional label fix read exactly as the backend wrote them.
    for (const row of SCHEDULE.filter(
      (item) => item.title_key !== "quarantine_fecal_exam" && item.title_key !== "quarantine_release",
    )) {
      expect(titles).toContain(row.title);
    }
  });
});
