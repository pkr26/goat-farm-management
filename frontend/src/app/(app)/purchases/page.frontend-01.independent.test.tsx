/**
 * frontend-01 independent verification (round 1): a purchase batch's open
 * quarantine schedule, end to end from GET /api/purchases/{id}.
 *
 * The schedule lists the eleven protocol duties with the backend's legacy
 * English titles (SC, FECAL_EXAM, FOUNDATION). In Telugu the manager must see
 * the corrected instructions (no grain on days 1–3, quarantine work last, the
 * health form's own fecal-exam label, 'under the skin'); in English the release
 * names the pen by its label and the fecal exam by the form's label.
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

const BATCH = {
  id: 5,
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

// models/helpers.py _QUARANTINE_PROTOCOL: (day, category, key, English title).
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

const TASKS = PROTOCOL.map(([day, category, key, title], index) => ({
  id: 100 + index,
  title,
  due_date: dueOn(day),
  status: "PENDING",
  category,
  auto_generated: true,
  animal_id: null,
  purchase_batch_id: 5,
  breeding_record_id: null,
  assigned_role_id: null,
  assigned_user_id: null,
  recur_days: null,
  completed_by_id: null,
  completed_at: null,
  verified_by_id: null,
  verified_at: null,
  verification_note: null,
  skipped_by_id: null,
  action_url: null,
  title_key: key,
  title_args: { batch_id: 5, day, due_date: dueOn(day) },
}));

beforeEach(() => {
  server.use(
    http.get("/api/purchases", () => HttpResponse.json({ batches: [BATCH], total: 1, limit: 50, offset: 0 })),
    http.get("/api/purchases/5", () =>
      HttpResponse.json({
        batch: BATCH,
        animals: [],
        tasks: TASKS,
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
  const row = (await screen.findByText("#5")).closest("tr") as HTMLElement;
  await user.click(within(row).getByRole("button", { name: translate(language, "purchases.table.view") }));
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByText(translate(language, "purchases.detail.openTasks", { count: 11 }));
  const titleColumn = 1;
  return within(dialog)
    .getAllByRole("row")
    .slice(1)
    .map((tableRow) => within(tableRow).getAllByRole("cell")[titleColumn]?.textContent ?? "")
    .filter((text) => text !== "");
}

describe("purchase batch quarantine schedule (frontend-01, independent round 1)", () => {
  it("lists the corrected Telugu instructions with no Latin codes", async () => {
    const titles = await openSchedule("te");
    expect(titles).toHaveLength(11);
    const joined = titles.join("\n");
    expect(joined).toContain("ఎండు మేత మాత్రమే — దాణా/ధాన్యం అస్సలు పెట్టకండి");
    expect(joined).toContain("క్వారంటైన్ మేకల పనులు మిగతా అన్ని మేకల తర్వాత చివర్లో చేయండి");
    expect(joined).toContain("'మల పరీక్ష' ఆరోగ్య నమోదుగా");
    // animals-01-fu re-baseline: the release takes the pen word (దొడ్డికి),
    // never a loose 'కు' after the pen's name.
    expect(joined).toContain("రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఫౌండేషన్ దొడ్డికి విడుదల");
    // Every subcutaneous dose says so in Telugu.
    expect(joined.match(/చర్మం కింద/g)).toHaveLength(5);
    expect(joined).not.toMatch(/\bSC\b|FECAL_EXAM|FOUNDATION|దృఢమేత|కిల్డ్|చివరగా నడపండి/);
    for (const [, , , english] of PROTOCOL) expect(titles).not.toContain(english);
  });

  it("names the release pen and the fecal-exam record by their labels in English", async () => {
    const titles = await openSchedule("en");
    // frontend-04: every protocol duty leads with its batch label.
    // animals-fu-01 (rider 5): one English pattern for the release keys.
    expect(titles).toContain(
      "[Batch #5] Day 45: 10% zinc sulfate footbath → release to the Foundation pen",
    );
    expect(titles).toContain(
      "[Batch #5] Day 13: fecal/dung sample exam — confirm day-4 deworm efficacy (record the result as a 'Fecal exam' health event)",
    );
    expect(titles.join("\n")).not.toMatch(/FECAL_EXAM|FOUNDATION/);
    // The vets' route abbreviation stays in English.
    expect(titles).toContain("[Batch #5] Day 10: vaccinate PPR (live viral, SC)");
  });
});
