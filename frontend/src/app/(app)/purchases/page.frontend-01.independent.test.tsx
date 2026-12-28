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
  await within(dialog).findByText(translate(language, "purchases.detail.openTasks", { count: 16 }));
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
    // quarantine-v2 re-baseline: the protocol v2's 16 scheduled steps (HS
    // included); the rest days point to the feeding plan (R6) and the day-13
    // fecal exam is the day-18 dung counts.
    expect(titles).toHaveLength(16);
    const joined = titles.join("\n");
    expect(joined).toContain("మేత ప్రణాళికలో చూపినదే పెట్టండి");
    expect(joined).toContain("క్వారంటైన్ మేకల పనులు మిగతా అన్ని మేకల తర్వాత చివర్లో చేయండి");
    expect(joined).toContain("పురుగుల గుడ్ల లెక్క కోసం ల్యాబ్‌కు");
    // animals-01-fu re-baseline: the release takes the pen word (దొడ్డికి),
    // never a loose 'కు' after the pen's name.
    expect(joined).toContain("రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఫౌండేషన్ దొడ్డికి విడుదల");
    // Every subcutaneous dose says so in Telugu (ET + TT twice, PPR, goat pox,
    // HS twice); FMD goes deep in the neck muscle.
    expect(joined.match(/చర్మం కింద/g)).toHaveLength(6);
    expect(joined.match(/మెడ కండరంలో లోతుగా/g)).toHaveLength(2);
    expect(joined).not.toMatch(/\bSC\b|FECAL_EXAM|FOUNDATION|దృఢమేత|కిల్డ్|చివరగా నడపండి/);
    for (const [, , , english] of PROTOCOL) expect(titles).not.toContain(english);
  });

  it("names the release pen by its label in English", async () => {
    const titles = await openSchedule("en");
    // frontend-04: every protocol duty leads with its batch label.
    // animals-fu-01 (rider 5): one English pattern for the release keys.
    expect(titles).toContain(
      "[Batch #5] Day 45: 10% zinc sulfate footbath → release to the Foundation pen",
    );
    expect(titles.join("\n")).not.toMatch(/FECAL_EXAM|FOUNDATION/);
    // quarantine-v2 re-baseline: the English names the route in words too.
    expect(titles).toContain(
      "[Batch #5] Day 11: PPR vaccine (live), 1 ml under the skin, for the goats listed — fitness check first; the vet supervises",
    );
  });
});
